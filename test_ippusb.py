#!/usr/bin/python3

## Copyright (C) 2026 Red Hat, Inc.
## Authors:
##  Alexander Pevzner <pzz@apevzner.com>
##  Ayush Singh <ayushsinghceee@gmail.com>

## This program is free software; you can redistribute it and/or modify
## it under the terms of the GNU General Public License as published by
## the Free Software Foundation; either version 2 of the License, or
## (at your option) any later version.

## This program is distributed in the hope that it will be useful,
## but WITHOUT ANY WARRANTY; without even the implied warranty of
## MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
## GNU General Public License for more details.

## You should have received a copy of the GNU General Public License
## along with this program; if not, write to the Free Software
## Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.

import json
import os
import socket
import threading
import pytest

import ippusb


class _MockUnixSocketServer:
    def __init__(self, socket_path, handler_callback):
        self.socket_path = socket_path
        self.handler_callback = handler_callback
        self.server_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server_sock.bind(socket_path)
        self.server_sock.listen(5)
        self._running = True
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while self._running:
            try:
                client_sock, _ = self.server_sock.accept()
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(client_sock,), daemon=True).start()

    def _handle_client(self, client_sock):
        try:
            req_data = b""
            while b"\r\n\r\n" not in req_data:
                chunk = client_sock.recv(4096)
                if not chunk:
                    break
                req_data += chunk
            if not req_data:
                client_sock.close()
                return

            header_part, _, body_part = req_data.partition(b"\r\n\r\n")
            lines = header_part.decode("utf-8").split("\r\n")
            method, path = lines[0].split(" ")[:2]

            content_len = 0
            for line in lines[1:]:
                if line.lower().startswith("content-length:"):
                    content_len = int(line.split(":", 1)[1].strip())

            while len(body_part) < content_len:
                chunk = client_sock.recv(4096)
                if not chunk:
                    break
                body_part += chunk

            status_code, resp_headers, resp_body = self.handler_callback(
                method, path, body_part.decode("utf-8", errors="replace"))

            reason = "OK" if status_code == 200 else ("Not Found" if status_code == 404 else "Error")
            resp = f"HTTP/1.1 {status_code} {reason}\r\n"
            for k, v in resp_headers.items():
                resp += f"{k}: {v}\r\n"
            resp += f"Content-Length: {len(resp_body)}\r\n\r\n{resp_body}"
            client_sock.sendall(resp.encode("utf-8"))
        except Exception:
            pass
        finally:
            try:
                client_sock.close()
            except Exception:
                pass

    def close(self):
        self._running = False
        try:
            self.server_sock.close()
        except Exception:
            pass
        if os.path.exists(self.socket_path):
            try:
                os.unlink(self.socket_path)
            except Exception:
                pass


def test_parse_version():
    assert ippusb.parse_version("0.9.35") == (0, 9, 35)
    assert ippusb.parse_version("0.9.35-1") == (0, 9, 35, 1)
    assert ippusb.parse_version("0.9.22") == (0, 9, 22)
    assert ippusb.parse_version("v0.9.35\n") == (0, 9, 35)
    assert ippusb.parse_version("0.9.35-rc1") == (0, 9, 35)
    assert ippusb.parse_version("") == ()
    assert ippusb.parse_version("   ") == ()
    assert ippusb.parse_version(None) == ()
    assert ippusb.parse_version(123) == ()
    assert ippusb.parse_version("<html>500</html>") == ()
    assert ippusb.parse_version("Not Found") == ()
    assert ippusb.parse_version("error404") == ()
    assert ippusb.parse_version("500") == ()


def test_version_200_supported(tmp_path):
    sock_path = str(tmp_path / "ctrl.sock")
    server = _MockUnixSocketServer(sock_path, lambda m, p, b: (200, {"Content-Type": "text/plain"}, "0.9.35\n"))
    try:
        assert ippusb.get_api_version(socket_path=sock_path) == "0.9.35"
        assert ippusb.is_control_api_available(socket_path=sock_path) is True
    finally:
        server.close()


def test_version_200_below_min_version(tmp_path):
    sock_path = str(tmp_path / "ctrl.sock")
    server = _MockUnixSocketServer(sock_path, lambda m, p, b: (200, {"Content-Type": "text/plain"}, "0.9.34"))
    try:
        assert ippusb.get_api_version(socket_path=sock_path) == "0.9.34"
        assert ippusb.is_control_api_available(socket_path=sock_path) is False
    finally:
        server.close()


def test_version_404_assumes_0_9_22(tmp_path):
    sock_path = str(tmp_path / "ctrl.sock")
    server = _MockUnixSocketServer(sock_path, lambda m, p, b: (404, {}, "Not Found"))
    try:
        assert ippusb.get_api_version(socket_path=sock_path) == "0.9.22"
        assert ippusb.is_control_api_available(socket_path=sock_path) is False
    finally:
        server.close()


def test_socket_missing(tmp_path):
    sock_path = str(tmp_path / "nonexistent.sock")
    assert ippusb.get_api_version(socket_path=sock_path) is None
    assert ippusb.is_control_api_available(socket_path=sock_path) is False
    assert ippusb.set_device_disabled(device_uri="usb://HP/LaserJet", disabled=True, socket_path=sock_path) is False


def test_normalize_usb_uri():
    raw = "usb://Xerox/B235%20MFP?serial=34004H030206H&interface=1"
    assert ippusb._normalize_usb_uri(raw) == "usb://Xerox/B235%20MFP?serial=34004H030206H"
    assert ippusb._normalize_usb_uri("usb://HP/LaserJet?serial=ABC%20123&interface=1") == "usb://HP/LaserJet?serial=ABC%20123"
    assert ippusb._normalize_usb_uri("ipp://localhost:631") == "ipp://localhost:631"


def test_set_device_disabled_true(tmp_path):
    sock_path = str(tmp_path / "ctrl.sock")
    payloads = []

    def handler(method, path, body):
        if path == "/version":
            return 200, {"Content-Type": "text/plain"}, "0.9.35"
        if path == "/set/conf":
            payloads.append(json.loads(body))
            return 200, {"Content-Type": "application/json"}, json.dumps({"data": {}})
        return 404, {}, ""

    server = _MockUnixSocketServer(sock_path, handler)
    try:
        res = ippusb.set_device_disabled(
            device_uri="usb://Xerox/B235%20MFP?serial=34004H030206H&interface=1",
            disabled=True,
            socket_path=sock_path)
        assert res is True
        assert len(payloads) == 1
        assert payloads[0] == {
            "disabled": True,
            "usb_URI": "usb://Xerox/B235%20MFP?serial=34004H030206H"
        }
    finally:
        server.close()


def test_set_device_disabled_false(tmp_path):
    sock_path = str(tmp_path / "ctrl.sock")
    payloads = []

    def handler(method, path, body):
        if path == "/version":
            return 200, {"Content-Type": "text/plain"}, "0.9.35"
        if path == "/set/conf":
            payloads.append(json.loads(body))
            return 200, {"Content-Type": "application/json"}, json.dumps({"data": {}})
        return 404, {}, ""

    server = _MockUnixSocketServer(sock_path, handler)
    try:
        res = ippusb.set_device_disabled(
            device_uri="usb://Xerox/B235%20MFP?serial=34004H030206H",
            disabled=False,
            socket_path=sock_path)
        assert res is True
        assert len(payloads) == 1
        assert payloads[0] == {
            "disabled": False,
            "usb_URI": "usb://Xerox/B235%20MFP?serial=34004H030206H"
        }
    finally:
        server.close()


def test_set_device_disabled_api_unavailable(tmp_path):
    sock_path = str(tmp_path / "ctrl.sock")
    server = _MockUnixSocketServer(sock_path, lambda m, p, b: (404, {}, "Not Found"))
    try:
        res = ippusb.set_device_disabled(
            device_uri="usb://HP/LaserJet?serial=123",
            disabled=True,
            socket_path=sock_path)
        assert res is False
    finally:
        server.close()


def test_get_conf_success(tmp_path):
    sock_path = str(tmp_path / "ctrl.sock")
    data_payload = {
        "data": [
            {
                "usb_MFG": "Xerox",
                "usb_MDL": "B235 MFP",
                "usb_SN": "34004H030206H",
                "usb_HWID": "0924&9d3b",
                "usb_URI": "usb://Xerox/B235%20MFP?serial=34004H030206H",
                "disabled": True
            }
        ]
    }

    def handler(method, path, body):
        if path == "/version":
            return 200, {"Content-Type": "text/plain"}, "0.9.35"
        if path == "/get/conf":
            return 200, {"Content-Type": "application/json"}, json.dumps(data_payload)
        return 404, {}, ""

    server = _MockUnixSocketServer(sock_path, handler)
    try:
        conf = ippusb.get_conf(socket_path=sock_path)
        assert len(conf) == 1
        assert conf[0]["usb_SN"] == "34004H030206H"
        assert conf[0]["disabled"] is True

        disabled_devs = ippusb.get_disabled_devices(socket_path=sock_path)
        assert len(disabled_devs) == 1
    finally:
        server.close()


def test_get_conf_api_unavailable(tmp_path):
    sock_path = str(tmp_path / "ctrl.sock")
    server = _MockUnixSocketServer(sock_path, lambda m, p, b: (404, {}, "Not Found"))
    try:
        assert ippusb.get_conf(socket_path=sock_path) == []
        assert ippusb.get_disabled_devices(socket_path=sock_path) == []
        assert ippusb.get_disabled_device(device_uri="usb://HP/LaserJet", socket_path=sock_path) is None
    finally:
        server.close()


def test_get_disabled_device_matches_uri_and_serial(tmp_path):
    sock_path = str(tmp_path / "ctrl.sock")
    data_payload = {
        "data": [
            {
                "usb_MFG": "Xerox",
                "usb_MDL": "B235 MFP",
                "usb_SN": "34004H030206H",
                "usb_HWID": "0924&9d3b",
                "usb_URI": "usb://Xerox/B235%20MFP?serial=34004H030206H",
                "disabled": True
            }
        ]
    }

    def handler(method, path, body):
        if path == "/version":
            return 200, {"Content-Type": "text/plain"}, "0.9.35"
        if path == "/get/conf":
            return 200, {"Content-Type": "application/json"}, json.dumps(data_payload)
        return 404, {}, ""

    server = _MockUnixSocketServer(sock_path, handler)
    try:
        match_by_uri = ippusb.get_disabled_device(
            device_uri="usb://Xerox/B235%20MFP?serial=34004H030206H&interface=1",
            socket_path=sock_path)
        assert match_by_uri is not None
        assert match_by_uri["usb_SN"] == "34004H030206H"

        match_by_sn = ippusb.get_disabled_device(
            sn="34004H030206H",
            socket_path=sock_path)
        assert match_by_sn is not None

        no_match = ippusb.get_disabled_device(
            device_uri="usb://Brother/HL-L2350DW?serial=XYZ999",
            sn="XYZ999",
            socket_path=sock_path)
        assert no_match is None
    finally:
        server.close()


def test_get_disabled_device_not_disabled(tmp_path):
    sock_path = str(tmp_path / "ctrl.sock")
    data_payload = {
        "data": [
            {
                "usb_MFG": "Xerox",
                "usb_MDL": "B235 MFP",
                "usb_SN": "34004H030206H",
                "usb_HWID": "0924&9d3b",
                "usb_URI": "usb://Xerox/B235%20MFP?serial=34004H030206H",
                "disabled": False
            }
        ]
    }

    def handler(method, path, body):
        if path == "/version":
            return 200, {"Content-Type": "text/plain"}, "0.9.35"
        if path == "/get/conf":
            return 200, {"Content-Type": "application/json"}, json.dumps(data_payload)
        return 404, {}, ""

    server = _MockUnixSocketServer(sock_path, handler)
    try:
        dev = ippusb.get_disabled_device(
            device_uri="usb://Xerox/B235%20MFP?serial=34004H030206H",
            socket_path=sock_path)
        assert dev is None
    finally:
        server.close()


def test_get_devices_success_and_kyocera_txt_fallback(tmp_path):
    sock_path = str(tmp_path / "ctrl.sock")
    data_payload = {
        "data": [
            {
                "usb_HWID": "0482&069d",
                "usb_URI": "usb:///?serial=",
                "port": 60001,
                "status": "OK",
                "_ipp._tcp": {
                    "TXT": [
                        "usb_MFG=Kyocera",
                        "usb_MDL=ECOSYS M2040dn",
                        "usb_SER=VCF9192281",
                        "usb_HWID=0482&069d"
                    ],
                    "printer": True
                }
            }
        ]
    }

    def handler(method, path, body):
        if path == "/version":
            return 200, {"Content-Type": "text/plain"}, "0.9.35"
        if path == "/get/devices":
            return 200, {"Content-Type": "application/json"}, json.dumps(data_payload)
        return 404, {}, ""

    server = _MockUnixSocketServer(sock_path, handler)
    try:
        devs = ippusb.get_devices(socket_path=sock_path)
        assert len(devs) == 1

        active = ippusb.get_active_device(sn="VCF9192281", socket_path=sock_path)
        assert active is not None
        assert active["usb_MFG"] == "Kyocera"
        assert active["usb_MDL"] == "ECOSYS M2040dn"
        assert active["usb_SN"] == "VCF9192281"
        assert active["usb_URI"] == "usb://Kyocera/ECOSYS%20M2040dn?serial=VCF9192281"

        assert ippusb.get_active_device(sn="OTHER", socket_path=sock_path) is None
    finally:
        server.close()


def test_get_devices_api_unavailable(tmp_path):
    sock_path = str(tmp_path / "ctrl.sock")
    server = _MockUnixSocketServer(sock_path, lambda m, p, b: (404, {}, "Not Found"))
    try:
        assert ippusb.get_devices(socket_path=sock_path) == []
        assert ippusb.get_active_device(sn="VCF9192281", socket_path=sock_path) is None
    finally:
        server.close()


def test_get_devices_ignores_non_printing_scanners(tmp_path):
    sock_path = str(tmp_path / "ctrl.sock")
    data_payload = {
        "data": [
            {
                "usb_HWID": "1d6b&eeff",
                "usb_URI": "usb:///?serial=",
                "port": 60002,
                "status": "OK",
                "_uscan._tcp": {
                    "TXT": [
                        "usb_MFG=OpenPrinting",
                        "usb_MDL=eSCL Scanner",
                        "usb_SER=SN-ESCL-ONLY"
                    ],
                    "printer": False,
                    "scanner": True
                }
            },
            {
                "usb_MFG": "OpenPrinting",
                "usb_MDL": "IPP Scanner",
                "usb_SN": "SN-IPP-SCAN-ONLY",
                "usb_URI": "usb://OpenPrinting/IPP%20Scanner?serial=SN-IPP-SCAN-ONLY",
                "port": 60003,
                "status": "OK",
                "_ipp._tcp": {
                    "TXT": [
                        "usb_MFG=OpenPrinting",
                        "usb_MDL=IPP Scanner",
                        "usb_SER=SN-IPP-SCAN-ONLY"
                    ],
                    "printer": False,
                    "scanner": True
                }
            }
        ]
    }

    def handler(method, path, body):
        if path == "/version":
            return 200, {"Content-Type": "text/plain"}, "0.9.35"
        if path == "/get/devices":
            return 200, {"Content-Type": "application/json"}, json.dumps(data_payload)
        return 404, {}, ""

    server = _MockUnixSocketServer(sock_path, handler)
    try:
        assert ippusb.get_devices(socket_path=sock_path) == []
        assert ippusb.get_active_device(sn="SN-ESCL-ONLY", socket_path=sock_path) is None
        assert ippusb.get_active_device(sn="SN-IPP-SCAN-ONLY", socket_path=sock_path) is None
    finally:
        server.close()


def test_control_api_status_three_states(tmp_path):
    # 1. Missing socket -> not running
    missing_sock = str(tmp_path / "missing.sock")
    assert ippusb.get_control_api_status(socket_path=missing_sock) == ippusb.STATUS_NOT_RUNNING
    assert ippusb.get_control_api_status(socket_path=None) == ippusb.STATUS_NOT_RUNNING
    assert ippusb.get_control_api_status(socket_path="") == ippusb.STATUS_NOT_RUNNING

    # Stale socket (connection refused) -> not running
    stale_sock = str(tmp_path / "stale.sock")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(stale_sock)
    s.close()
    assert ippusb.get_control_api_status(socket_path=stale_sock) == ippusb.STATUS_NOT_RUNNING

    # 2a. 404 on /version -> running, unsupported (< 0.9.35)
    sock_404 = str(tmp_path / "ctrl_404.sock")
    srv_404 = _MockUnixSocketServer(sock_404, lambda m, p, b: (404, {}, "Not Found"))
    try:
        assert ippusb.get_control_api_status(socket_path=sock_404) == ippusb.STATUS_UNSUPPORTED
        assert ippusb.get_api_version(socket_path=sock_404) == "0.9.22"
        assert ippusb.is_control_api_available(socket_path=sock_404) is False
    finally:
        srv_404.close()

    # 2b. 0.9.34 on /version -> running, unsupported (< 0.9.35)
    sock_old = str(tmp_path / "ctrl_old.sock")
    srv_old = _MockUnixSocketServer(sock_old, lambda m, p, b: (200, {}, "0.9.34\n"))
    try:
        assert ippusb.get_control_api_status(socket_path=sock_old) == ippusb.STATUS_UNSUPPORTED
        assert ippusb.get_api_version(socket_path=sock_old) == "0.9.34"
        assert ippusb.is_control_api_available(socket_path=sock_old) is False
    finally:
        srv_old.close()

    # 3. 0.9.35+ on /version -> running, available
    sock_new = str(tmp_path / "ctrl_new.sock")
    srv_new = _MockUnixSocketServer(sock_new, lambda m, p, b: (200, {}, "0.9.35\n"))
    try:
        assert ippusb.get_control_api_status(socket_path=sock_new) == ippusb.STATUS_AVAILABLE
        assert ippusb.get_api_version(socket_path=sock_new) == "0.9.35"
        assert ippusb.is_control_api_available(socket_path=sock_new) is True
    finally:
        srv_new.close()


def test_version_robustness_unexpected_and_timeout(tmp_path):
    # Unexpected 500 status
    sock_500 = str(tmp_path / "ctrl_500.sock")
    srv_500 = _MockUnixSocketServer(sock_500, lambda m, p, b: (500, {}, "Internal Error"))
    try:
        assert ippusb.get_control_api_status(socket_path=sock_500) == ippusb.STATUS_UNSUPPORTED
        assert ippusb.get_api_version(socket_path=sock_500) is None
        assert ippusb.is_control_api_available(socket_path=sock_500) is False
    finally:
        srv_500.close()

    # Malformed 200 body
    for bad_body in ("", "   \n", "<html>500</html>", "not-a-version"):
        sock_bad = str(tmp_path / "ctrl_bad.sock")
        srv_bad = _MockUnixSocketServer(sock_bad, lambda m, p, b, body=bad_body: (200, {}, body))
        try:
            assert ippusb.get_control_api_status(socket_path=sock_bad) == ippusb.STATUS_UNSUPPORTED
            assert ippusb.get_api_version(socket_path=sock_bad) is None
            assert ippusb.is_control_api_available(socket_path=sock_bad) is False
        finally:
            srv_bad.close()

    # Invalid HTTP response
    sock_raw = str(tmp_path / "ctrl_raw.sock")
    raw_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    raw_sock.bind(sock_raw)
    raw_sock.listen(1)

    def serve_garbage():
        try:
            c, _ = raw_sock.accept()
            c.recv(1024)
            c.sendall(b"NOT_HTTP\r\n")
            c.close()
        except OSError:
            pass

    import threading
    t = threading.Thread(target=serve_garbage, daemon=True)
    t.start()
    try:
        assert ippusb.get_control_api_status(socket_path=sock_raw, timeout=0.5) == ippusb.STATUS_NOT_RUNNING
        assert ippusb.get_api_version(socket_path=sock_raw, timeout=0.5) is None
        assert ippusb.is_control_api_available(socket_path=sock_raw, timeout=0.5) is False
    finally:
        raw_sock.close()

    # Timeout
    sock_timeout = str(tmp_path / "ctrl_timeout.sock")
    timeout_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    timeout_sock.bind(sock_timeout)
    timeout_sock.listen(1)
    stop_evt = threading.Event()

    def serve_slow():
        try:
            c, _ = timeout_sock.accept()
            stop_evt.wait(1.0)
            c.close()
        except OSError:
            pass

    t2 = threading.Thread(target=serve_slow, daemon=True)
    t2.start()
    try:
        assert ippusb.get_control_api_status(socket_path=sock_timeout, timeout=0.1) == ippusb.STATUS_NOT_RUNNING
        assert ippusb.get_api_version(socket_path=sock_timeout, timeout=0.1) is None
        assert ippusb.is_control_api_available(socket_path=sock_timeout, timeout=0.1) is False
    finally:
        stop_evt.set()
        timeout_sock.close()
