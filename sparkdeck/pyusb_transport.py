"""Raw pyusb HID transport for python-elgato-streamdeck (no libhidapi needed).

Mirrors the hidapi semantics the library expects:
  - write_feature/read_feature -> control SET_REPORT/GET_REPORT (FEATURE)
  - write                      -> interrupt OUT endpoint (payload[0] = report id)
  - read                       -> non-blocking IN endpoint read (None if empty)

Only the system libusb-1.0 is needed (no libhidapi), so the Spark host stays
clean of extra system packages.
"""
import logging
import time

import usb.core
import usb.util

from StreamDeck.Transport.Transport import Transport, TransportError

log = logging.getLogger("sparkdeck.usb")

_REPORT_FEATURE = 3
_HID_SET_REPORT, _HID_GET_REPORT = 0x09, 0x01


class PyUsbTransport(Transport):
    @staticmethod
    def probe():
        import usb  # noqa: F401  (raises if pyusb missing)

    def enumerate(self, vid, pid):
        devs = list(usb.core.find(find_all=True, idVendor=vid, idProduct=pid))
        return [self.Device(d) for d in devs]

    class Device(Transport.Device):
        def __init__(self, dev):
            self._dev = dev
            self._open = False
            self._claimed = False
            self._iface = None
            self._ep_in = None
            self._ep_out = None
            self._path = f"{dev.bus}:{dev.address}"

        # -- metadata ------------------------------------------------------
        def vendor_id(self):
            return self._dev.idVendor

        def product_id(self):
            return self._dev.idProduct

        def path(self):
            return self._path

        def is_open(self):
            return self._open

        def connected(self):
            try:
                self._dev.get_active_configuration()
                return True
            except Exception:
                return False

        # -- lifecycle -----------------------------------------------------
        def open(self):
            if self._open:
                return
            dev = self._dev
            try:
                # A prior half-dead session can wedge the device's control
                # endpoint (SET_REPORT then times out). A soft reset before we
                # claim restores it; cheap (once per daemon start).
                try:
                    usb.util.release_interface(dev, 0)
                    dev.reset()
                    time.sleep(1.0)
                except Exception:
                    pass
                try:
                    cfg = dev.get_active_configuration()
                except usb.core.USBError:
                    dev.set_configuration()
                    cfg = dev.get_active_configuration()
                iface = None
                for intf in cfg:
                    if intf.bInterfaceClass == 0x03:  # HID
                        iface = intf
                        break
                if iface is None:
                    raise TransportError("No HID interface found")
                try:
                    if dev.is_kernel_driver_active(iface.bInterfaceNumber):
                        dev.detach_kernel_driver(iface.bInterfaceNumber)
                except (NotImplementedError, usb.core.USBError):
                    pass
                usb.util.claim_interface(dev, iface.bInterfaceNumber)
                self._claimed = True
                self._iface = iface
                self._ep_in = usb.util.find_descriptor(
                    iface,
                    custom_match=lambda e: usb.util.endpoint_direction(
                        e.bEndpointAddress
                    )
                    == usb.util.ENDPOINT_IN,
                )
                self._ep_out = usb.util.find_descriptor(
                    iface,
                    custom_match=lambda e: usb.util.endpoint_direction(
                        e.bEndpointAddress
                    )
                    == usb.util.ENDPOINT_OUT,
                )
                self._open = True
                log.debug("opened %s iface=%s ep_in=%s ep_out=%s", self._path,
                          iface.bInterfaceNumber,
                          hex(self._ep_in.bEndpointAddress) if self._ep_in else None,
                          hex(self._ep_out.bEndpointAddress) if self._ep_out else None)
            except Exception:
                self.close()
                raise

        def close(self):
            if self._claimed:
                try:
                    usb.util.release_interface(self._dev, self._iface.bInterfaceNumber)
                except Exception:
                    pass
                self._claimed = False
            try:
                usb.util.dispose_resources(self._dev)
            except Exception:
                pass
            self._open = False

        # -- reports -------------------------------------------------------
        def write_feature(self, payload):
            if not self._open:
                raise TransportError("Device not open.")
            payload = bytes(payload)
            # Linux hidraw/HIDIOCSFEATURE sends the buffer INCLUDING the report
            # id byte on the wire (kernel quirk) — mirror that here.
            n = self._dev.ctrl_transfer(
                0x21, _HID_SET_REPORT,
                (_REPORT_FEATURE << 8) | payload[0],
                self._iface.bInterfaceNumber,
                payload, 5000,
            )
            return n

        def read_feature(self, report_id, length):
            if not self._open:
                raise TransportError("Device not open.")
            data = self._dev.ctrl_transfer(
                0xA1, _HID_GET_REPORT,
                (_REPORT_FEATURE << 8) | report_id,
                self._iface.bInterfaceNumber,
                length, 5000,
            )
            return bytes([report_id]) + bytes(data)

        def write(self, payload):
            if not self._open or self._ep_out is None:
                raise TransportError("Device not open / no OUT endpoint.")
            return self._dev.write(self._ep_out.bEndpointAddress, bytes(payload), 5000)

        def read(self, length):
            if not self._open or self._ep_in is None:
                raise TransportError("Device not open / no IN endpoint.")
            try:
                # The Plus can send a full interrupt packet even though the
                # library only decodes the short control-report prefix.
                packet_size = self._ep_in.wMaxPacketSize & 0x7ff
                data = self._dev.read(self._ep_in.bEndpointAddress, max(length, packet_size), 10)
            except usb.core.USBError as e:
                # The 1.x StreamDeck base class CLOSES the device on any
                # TransportError from read — only a true disconnect (ENODEV)
                # deserves that. Treat everything else as "no report yet".
                if e.errno in (110, 12, 4, 71, 32, 5, 11, 75):  # transient interrupt-read failures
                    return None
                log.warning("Stream Deck USB read failed at %s: %s", self._path, e)
                raise TransportError(str(e)) from e
            return bytes(data[:length]) if data else None
