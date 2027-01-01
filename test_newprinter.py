#!/usr/bin/python3

## Copyright (C) 2015 Red Hat, Inc.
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

import gi
import tempfile
import threading
import time
import pytest
import newprinter
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, GLib
from unittest.mock import ANY, MagicMock, patch
import cupshelpers
import cups
import authconn

class MockPrinter:
    def __init__(self, uri):
        self.device_uri = uri

class MockExistingPrinter:
    def __init__(self, name):
        self.discovered = False
        self.name = name

class MockDevice:
    def __init__(self, uri):
        self.uri = uri

def test_configured_uri_exact_match():
    dev = MockDevice("ipp://printer/ipp/print")
    printers = {"Printer1": MockPrinter("ipp://printer/ipp/print")}
    filtered = newprinter._filter_configured_devices([dev], printers)
    assert len(filtered) == 0

def test_configured_uri_no_match():
    dev = MockDevice("ipp://other-printer/ipp/print")
    printers = {"Printer1": MockPrinter("ipp://printer/ipp/print")}
    filtered = newprinter._filter_configured_devices([dev], printers)
    assert len(filtered) == 1
    assert filtered[0].uri == "ipp://other-printer/ipp/print"

def test_configured_uri_missing():
    dev = MockDevice("ipp://printer/ipp/print")
    printers = {
        "Printer1": MockPrinter(None),
        "Printer2": MockPrinter("")
    }
    filtered = newprinter._filter_configured_devices([dev], printers)
    assert len(filtered) == 1

def test_multiple_configured_printers():
    dev1 = MockDevice("usb://dev1")
    dev2 = MockDevice("usb://dev2")
    dev3 = MockDevice("usb://dev3") # not configured
    printers = {
        "P1": MockPrinter("usb://dev1"),
        "P2": MockPrinter("usb://dev2")
    }
    filtered = newprinter._filter_configured_devices([dev1, dev2, dev3], printers)
    assert len(filtered) == 1
    assert filtered[0].uri == "usb://dev3"

def test_default_ports_normalization():
    tests = [
        ("socket://192.168.1.5", "socket://192.168.1.5:9100"),
        ("http://192.168.1.5", "http://192.168.1.5:80"),
        ("https://192.168.1.5", "https://192.168.1.5:443"),
        ("ipp://192.168.1.5", "ipp://192.168.1.5:631"),
        ("ipps://192.168.1.5", "ipps://192.168.1.5:631"),
        ("lpd://192.168.1.5", "lpd://192.168.1.5:515"),
        ("IPP://192.168.1.5:631", "ipp://192.168.1.5"),
    ]
    for disc_uri, conf_uri in tests:
        dev = MockDevice(disc_uri)
        printers = {"Printer1": MockPrinter(conf_uri)}
        filtered = newprinter._filter_configured_devices([dev], printers)
        assert len(filtered) == 0, f"Expected match between {disc_uri} and {conf_uri}"

def test_different_port_no_match():
    dev = MockDevice("socket://192.168.1.5:1234")
    printers = {"Printer1": MockPrinter("socket://192.168.1.5:9100")}
    filtered = newprinter._filter_configured_devices([dev], printers)
    assert len(filtered) == 1, "Different ports should not match"

def test_hp_no_device_found_does_not_match_real_printer():
    dev = MockDevice("hp:/no_device_found")
    printers = {"Printer1": MockPrinter("hp:/net/printer?ip=1.2.3.4")}
    filtered = newprinter._filter_configured_devices([dev], printers)
    assert len(filtered) == 1, "hp:/no_device_found should not match a real HP printer"

def test_filter_configured_devices_multiprotocol_hidden():
    """A discovered printer with ipps:// and lpd:// sharing DNS-SD name, configured as ipps://, hides both."""
    dev_ipps = cupshelpers.Device("ipps://Xerox%20B235._ipps._tcp.local/",
                                  **{"device-class": "network",
                                     "device-make-and-model": "Xerox B235 MFP",
                                     "device-id": "MFG:Xerox;MDL:B235 MFP;"})
    dev_lpd = cupshelpers.Device("lpd://Xerox%20B235._printer._tcp.local/",
                                 **{"device-class": "network",
                                    "device-make-and-model": "Xerox B235 MFP",
                                    "device-id": "MFG:Xerox;MDL:B235 MFP;"})
    printers = {"Xerox": MockPrinter("ipps://Xerox%20B235._ipps._tcp.local/")}
    filtered = newprinter._filter_configured_devices([dev_ipps, dev_lpd], printers)
    assert len(filtered) == 0, "Both IPP and LPD connections of the configured printer must be hidden"

def test_filter_configured_devices_unrelated_printer_visible():
    """Unrelated printer stays visible when multi-protocol printer is hidden."""
    dev_ipps = cupshelpers.Device("ipps://Xerox%20B235._ipps._tcp.local/",
                                  **{"device-class": "network",
                                     "device-make-and-model": "Xerox B235 MFP",
                                     "device-id": "MFG:Xerox;MDL:B235 MFP;"})
    dev_lpd = cupshelpers.Device("lpd://Xerox%20B235._printer._tcp.local/",
                                 **{"device-class": "network",
                                    "device-make-and-model": "Xerox B235 MFP",
                                    "device-id": "MFG:Xerox;MDL:B235 MFP;"})
    dev_hp = cupshelpers.Device("usb://HP/LaserJet?serial=ABC",
                                **{"device-class": "direct",
                                   "device-make-and-model": "HP LaserJet",
                                   "device-id": "MFG:HP;MDL:LaserJet;SN:ABC;"})
    printers = {"Xerox": MockPrinter("ipps://Xerox%20B235._ipps._tcp.local/")}
    filtered = newprinter._filter_configured_devices([dev_ipps, dev_lpd, dev_hp], printers)
    assert len(filtered) == 1
    assert filtered[0].uri == dev_hp.uri

def test_filter_configured_devices_identical_models_different_hosts_separate():
    """Two identical models with different DNS-SD hosts stay separate."""
    dev_x1 = cupshelpers.Device("ipps://Xerox%201._ipps._tcp.local/",
                                **{"device-class": "network",
                                   "device-make-and-model": "Xerox B235 MFP",
                                   "device-id": "MFG:Xerox;MDL:B235 MFP;"})
    dev_x2 = cupshelpers.Device("ipps://Xerox%202._ipps._tcp.local/",
                                **{"device-class": "network",
                                   "device-make-and-model": "Xerox B235 MFP",
                                   "device-id": "MFG:Xerox;MDL:B235 MFP;"})
    printers = {"Xerox1": MockPrinter("ipps://Xerox%201._ipps._tcp.local/")}
    filtered = newprinter._filter_configured_devices([dev_x1, dev_x2], printers)
    assert len(filtered) == 1
    assert filtered[0].uri == dev_x2.uri

def test_filter_configured_devices_no_configured_queues_all_visible():
    """With no configured queues, all discovered devices remain visible."""
    dev_ipps = cupshelpers.Device("ipps://Xerox%20B235._ipps._tcp.local/",
                                  **{"device-class": "network",
                                     "device-make-and-model": "Xerox B235 MFP",
                                     "device-id": "MFG:Xerox;MDL:B235 MFP;"})
    dev_lpd = cupshelpers.Device("lpd://Xerox%20B235._printer._tcp.local/",
                                 **{"device-class": "network",
                                    "device-make-and-model": "Xerox B235 MFP",
                                    "device-id": "MFG:Xerox;MDL:B235 MFP;"})
    filtered = newprinter._filter_configured_devices([dev_ipps, dev_lpd], {})
    assert len(filtered) == 2

def test_filter_configured_devices_same_ip_different_queues_stay_separate():
    """Two queues on the same host/IP without DNS-SD must not be merged or hidden together."""
    dev1 = MockDevice("socket://192.168.1.50:9100")
    dev2 = MockDevice("socket://192.168.1.50:9101")
    printers = {"Printer1": MockPrinter("socket://192.168.1.50:9100")}
    filtered = newprinter._filter_configured_devices([dev1, dev2], printers)
    assert len(filtered) == 1
    assert filtered[0].uri == dev2.uri



def test_protocol_from_dnssd_uri():
    assert newprinter._protocol_from_dnssd_uri("dnssd://OpenPrinting%20LPD%20Printer._printer._tcp.local/?uuid=123") == "lpd"
    assert newprinter._protocol_from_dnssd_uri("dnssd://OpenPrinting%20LPD%20Printer._printer._tcp.local/") == "lpd"
    assert newprinter._protocol_from_dnssd_uri("lpd://OpenPrinting%20LPD%20Printer._printer._tcp.local/") == "lpd"
    assert newprinter._protocol_from_dnssd_uri("dnssd://OpenPrinting%20AppSocket%20Printer._pdl-datastream._tcp.local/?uuid=123") == "socket"
    assert newprinter._protocol_from_dnssd_uri("dnssd://OpenPrinting%20AppSocket%20Printer._pdl-datastream._tcp.local/") == "socket"
    assert newprinter._protocol_from_dnssd_uri("socket://OpenPrinting%20AppSocket%20Printer._pdl-datastream._tcp.local/") == "socket"
    assert newprinter._protocol_from_dnssd_uri("socket://192.168.1.102") == "socket"
    assert newprinter._protocol_from_dnssd_uri("socket://printer.example.com") == "socket"
    assert newprinter._protocol_from_dnssd_uri("dnssd://Xerox%20B235%20MFP._ipp._tcp.local/?uuid=123") == "ipp"
    assert newprinter._protocol_from_dnssd_uri("dnssd://Xerox%20B235%20MFP._ipp._tcp.local") == "ipp"
    assert newprinter._protocol_from_dnssd_uri("ipp://Xerox%20B235%20MFP._ipp._tcp.local/") == "ipp"
    assert newprinter._protocol_from_dnssd_uri("dnssd://Xerox%20B235%20MFP._ipps._tcp.local//?uuid=123") == "ipps"
    assert newprinter._protocol_from_dnssd_uri("dnssd://Xerox%20B235%20MFP._ipps._tcp.local//") == "ipps"
    assert newprinter._protocol_from_dnssd_uri("ipps://Xerox%20B235%20MFP._ipps._tcp.local/") == "ipps"
    assert newprinter._protocol_from_dnssd_uri("http://printer/") is None
    assert newprinter._protocol_from_dnssd_uri("") is None
    assert newprinter._protocol_from_dnssd_uri(None) is None


def test_canonical_dnssd_uri():
    assert newprinter._canonical_dnssd_uri("dnssd://OpenPrinting%20LPD%20Printer._printer._tcp.local/?uuid=123") == "lpd://OpenPrinting%20LPD%20Printer._printer._tcp.local/"
    assert newprinter._canonical_dnssd_uri("dnssd://OpenPrinting%20LPD%20Printer._printer._tcp.local/") == "lpd://OpenPrinting%20LPD%20Printer._printer._tcp.local/"
    assert newprinter._canonical_dnssd_uri("dnssd://OpenPrinting%20AppSocket%20Printer._pdl-datastream._tcp.local/?uuid=123") == "socket://OpenPrinting%20AppSocket%20Printer._pdl-datastream._tcp.local/"
    assert newprinter._canonical_dnssd_uri("dnssd://OpenPrinting%20AppSocket%20Printer._pdl-datastream._tcp.local/") == "socket://OpenPrinting%20AppSocket%20Printer._pdl-datastream._tcp.local/"
    assert newprinter._canonical_dnssd_uri("dnssd://Xerox%20B235%20MFP._ipp._tcp.local/?uuid=123") == "ipp://Xerox%20B235%20MFP._ipp._tcp.local/"
    assert newprinter._canonical_dnssd_uri("dnssd://Xerox%20B235%20MFP._ipp._tcp.local") == "ipp://Xerox%20B235%20MFP._ipp._tcp.local/"
    assert newprinter._canonical_dnssd_uri("dnssd://Xerox%20B235%20MFP._ipps._tcp.local//?uuid=123") == "ipps://Xerox%20B235%20MFP._ipps._tcp.local/"
    assert newprinter._canonical_dnssd_uri("dnssd://Xerox%20B235%20MFP._ipps._tcp.local//") == "ipps://Xerox%20B235%20MFP._ipps._tcp.local/"
    assert newprinter._canonical_dnssd_uri("lpd://Printer._printer._tcp.local/") == "lpd://Printer._printer._tcp.local/"
    assert newprinter._canonical_dnssd_uri("socket://192.168.1.102") == "socket://192.168.1.102/"
    assert newprinter._canonical_dnssd_uri("ipp://printer/") == "ipp://printer/"
    assert newprinter._canonical_dnssd_uri("http://printer/") == "http://printer/"


def test_classify_network_device():
    dev = cupshelpers.Device("dnssd://OpenPrinting%20LPD%20Printer._printer._tcp.local/?uuid=cbca9fde-d208-4156-9a2f-82857dd0be5f", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("lpd://OpenPrinting%20LPD%20Printer._printer._tcp.local/", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("dnssd://Printer._printer._tcp.local/", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("dnssd://Printer._pdl-datastream._tcp.local/", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("socket://Printer._pdl-datastream._tcp.local/", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("dnssd://Printer._ipp._tcp.local/", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("dnssd://Printer._ipps._tcp.local/", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("socket://192.168.1.102:9100", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "LEGACY"

    dev = cupshelpers.Device("socket://192.168.1.102", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "LEGACY"

    dev = cupshelpers.Device("socket://printer.local", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("socket://printer.example.com", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("lpd://192.168.1.102/", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "LEGACY"

    dev = cupshelpers.Device("lpd://192.168.1.102", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "LEGACY"

    dev = cupshelpers.Device("lpd://192.168.1.102/queue", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "LEGACY"

    dev = cupshelpers.Device("lpd://printer.local/queue", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("ipp://192.168.1.102/ipp/print", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "LEGACY"

    dev = cupshelpers.Device("ipp://192.168.1.102/", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "LEGACY"

    dev = cupshelpers.Device("ipp://printer.local/", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("ipp://printer.example.com/ipp/print", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("ipps://192.168.1.102/ipp/print", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "LEGACY"

    dev = cupshelpers.Device("ipps://192.168.1.102/", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "LEGACY"

    dev = cupshelpers.Device("ipps://printer.local/", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("ipps://printer.example.com/ipp/print", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "DNS_SD"

    dev = cupshelpers.Device("bjnp://printer.example.com", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "LEGACY"

    dev = cupshelpers.Device("bluetooth://XX:XX:XX:XX:XX:XX", **{"device-class": "network"})
    assert newprinter._classify_network_device(dev) == "LEGACY"


def test_classify_network_device_with_physical_device():
    from PhysicalDevice import PhysicalDevice

    d1 = cupshelpers.Device(
        "dnssd://OpenPrinting%20LPD%20Printer._printer._tcp.local/?uuid=cbca9fde-d208-4156-9a2f-82857dd0be5f",
        **{"device-class": "network", "device-make-and-model": "OpenPrinting LPD Printer"})
    d2 = cupshelpers.Device(
        "lpd://OpenPrinting%20LPD%20Printer._printer._tcp.local/",
        **{"device-class": "network", "device-make-and-model": "OpenPrinting LPD Printer"})
    pd = PhysicalDevice(d1)
    pd.add_device(d2)
    assert len(pd.get_devices()) == 1
    assert newprinter._classify_network_device(pd) == "DNS_SD"
    assert newprinter._classify_network_device(pd.get_devices()[0], pd) == "DNS_SD"

    d_sock1 = cupshelpers.Device(
        "dnssd://OpenPrinting%20AppSocket%20Printer._pdl-datastream._tcp.local/?uuid=123",
        **{"device-class": "network", "device-make-and-model": "OpenPrinting AppSocket Printer"})
    d_sock2 = cupshelpers.Device(
        "socket://OpenPrinting%20AppSocket%20Printer._pdl-datastream._tcp.local/",
        **{"device-class": "network", "device-make-and-model": "OpenPrinting AppSocket Printer"})
    pd_sock = PhysicalDevice(d_sock1)
    pd_sock.add_device(d_sock2)
    assert len(pd_sock.get_devices()) == 1
    assert newprinter._classify_network_device(pd_sock) == "DNS_SD"
    assert newprinter._classify_network_device(pd_sock.get_devices()[0], pd_sock) == "DNS_SD"

    d_lpd_ip = cupshelpers.Device(
        "lpd://192.168.1.102/",
        **{"device-class": "network", "device-make-and-model": "Legacy LPD Printer"})
    pd_lpd_ip = PhysicalDevice(d_lpd_ip)
    assert newprinter._classify_network_device(pd_lpd_ip) == "LEGACY"
    assert newprinter._classify_network_device(pd_lpd_ip.get_devices()[0], pd_lpd_ip) == "LEGACY"

    d_sock_ip = cupshelpers.Device(
        "socket://192.168.1.102:9100",
        **{"device-class": "network", "device-make-and-model": "Legacy Socket Printer"})
    pd_sock_ip = PhysicalDevice(d_sock_ip)
    assert newprinter._classify_network_device(pd_sock_ip) == "LEGACY"
    assert newprinter._classify_network_device(pd_sock_ip.get_devices()[0], pd_sock_ip) == "LEGACY"


def test_device_from_object_explicit_kwargs():
    """Verify _device_from_object passes expected device-* keywords to Device.__init__."""
    class DummyObj:
        def __init__(self):
            self.uri = "ipp://192.168.1.5/ipp/print"
            self.id = "MFG:Test;MDL:Printer;"
            self.make_and_model = "Test Printer"
            self.info = "Test Info"
            self.location = "Room 101"
            self.device_class = "network"

    dev = newprinter._device_from_object(DummyObj())
    assert dev is not None
    assert dev.id == "MFG:Test;MDL:Printer;"
    assert dev.make_and_model == "Test Printer"
    assert dev.info == "Test Info"
    assert dev.location == "Room 101"
    assert dev.device_class == "network"


class MockPPDAttr:
    def __init__(self, value):
        self.value = value


class MockCupsPPD:
    def __init__(self, attrs):
        self.attrs = attrs

    def findAttr(self, name):
        if name in self.attrs:
            return MockPPDAttr(self.attrs[name])
        return None


class MockPPDsCache:
    def __init__(self, data):
        self.data = data

    def getInfoFromPPDName(self, name):
        if name in self.data:
            return self.data[name]
        raise KeyError(name)


def test_driver_name_from_cups_ppd(monkeypatch):
    import cups
    monkeypatch.setattr(cups, "PPD", MockCupsPPD)

    ppd = MockCupsPPD({"NickName": "HP LaserJet 1200", "modelName": "HP LaserJet"})

    assert newprinter._get_driver_name_from_ppd(ppd, None) == "HP LaserJet 1200"

    ppd2 = MockCupsPPD({"modelName": "HP LaserJet"})
    assert newprinter._get_driver_name_from_ppd(ppd2, None) == "HP LaserJet"


def test_driver_name_from_string():
    cache = MockPPDsCache({
        "foomatic:HP-LaserJet_1200-pxlmono.ppd": {"ppd-make-and-model": "HP LaserJet 1200 Foomatic/pxlmono"},
        "some-other-driver.ppd": {"ppd-make-and-model": ["HP LaserJet", "Something else"]}
    })

    assert newprinter._get_driver_name_from_ppd("raw", cache) == "Raw Queue"
    assert newprinter._get_driver_name_from_ppd(None, cache) == ""
    assert newprinter._get_driver_name_from_ppd("", cache) == ""
    assert newprinter._get_driver_name_from_ppd("foomatic:HP-LaserJet_1200-pxlmono.ppd", cache) == "HP LaserJet 1200 Foomatic/pxlmono"
    assert newprinter._get_driver_name_from_ppd("some-other-driver.ppd", cache) == "HP LaserJet"
    assert newprinter._get_driver_name_from_ppd("unknown.ppd", cache) == "unknown.ppd"


def test_driver_name_from_cups_ppd_missing_attrs(monkeypatch):
    import cups
    monkeypatch.setattr(cups, "PPD", MockCupsPPD)

    ppd = MockCupsPPD({"OtherAttr": "Value"})

    assert newprinter._get_driver_name_from_ppd(ppd, None) == ""

class DummyGUI(newprinter.NewPrinterGUI):
    def __init__(self):
        self.ppds = None
        self.dialog_mode = "printer"
        self.device = cupshelpers.Device("ipp://localhost:60000/ipp/print", **{"device-info": "driverless"})
        if "driverless" in self.device.info:
            self.device.driverless = True
        self.device.type = "ipp"
        self.remotecupsqueue = False
        self.id_matched_ppdnames = []
        self.exactdrivermatch = False
        self.nextnptab_rerun = False
        self.devid = None
        self.searchedfordriverpackages = True
        self.fetchDevices_conn = None
        self.printer_finder = None
        self.founddownloadabledrivers = False
        self.rbtnNPDownloadableDriverSearch = MagicMock()
        self.rbtnNPDownloadableDriverSearch.get_active.return_value = False
        self.rbtnNPFoomatic = MagicMock()
        self.rbtnNPFoomatic.get_active.return_value = True
        self.rbtnNPPPD = MagicMock()
        self.rbtnNPPPD.get_active.return_value = False
        self.auto_make = ""
        self.auto_model = ""
        self.auto_driver = None
        self.ppdsloader = None
        self.installed_driver_files = []

def get_dummy_gui():
    np = DummyGUI()
    np._loadPPDsForDevice = MagicMock()
    np._installPrinterFromDeviceID = MagicMock(return_value="install_done")
    np.getNetworkPrinterMakeModel = MagicMock()
    np.getDeviceURI = MagicMock(return_value="ipp://localhost:60000/ipp/print")
    np.dec_spinner_task = MagicMock()
    np.cups = MagicMock()
    np.cups.getServerPPD = MagicMock(return_value='/tmp/mock.ppd')
    return np

def test_driverless_skip_snmp():
    np = get_dummy_gui()
    np._selectDeviceForInstallation("ipp://localhost:60000/ipp/print")
    np.getNetworkPrinterMakeModel.assert_not_called()

def test_driverless_loads_ppds_on_forward():
    np = get_dummy_gui()
    np._selectDeviceForInstallation = MagicMock()
    np._installHPScannerFilesIfNeeded = MagicMock()
    res = np._handlePrinterInstallationStage(newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1)
    np._loadPPDsForDevice.assert_called_once()
    assert res == newprinter.NewPrinterGUI.INSTALL_RESULT_OPS_PENDING

def test_driverless_install_device_id():
    np = get_dummy_gui()
    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)
    np._validateDriverlessPPD = MagicMock(return_value="mock_ppd_object")
    real_install(None, 1, 1)
    expected_ppd = "driverless:ipp://localhost:60000/ipp/print"
    np._installPrinterOrSearchForDriver.assert_called_with(None, expected_ppd, "exact", 1, 1)

    # E. Working driverless:
    # - validation succeeds
    # - no _driverless_failed state
    # - existing driverless behavior remains unchanged
    assert not getattr(np.device, '_driverless_failed', False)

def test_driverless_search_driver():
    np = get_dummy_gui()
    real_search = newprinter.NewPrinterGUI._installPrinterOrSearchForDriver.__get__(np)
    np.ppds = None  # Ensure ppds is None as it would be from skipping load
    np.fillDriverList = MagicMock()
    np.fillMakeList = MagicMock()
    ppdname = "driverless:ipp://localhost:60000/ipp/print"
    real_search(None, ppdname, "exact", 0, 0)
    assert np.exactdrivermatch
    assert np.auto_make == "Generic"
    assert np.auto_model == "Driverless IPP"
    assert np.auto_driver == ppdname
    np.fillDriverList.assert_not_called()
    np.fillMakeList.assert_not_called()

def test_driverless_get_np_ppd(monkeypatch):

    monkeypatch.setattr(cups, "PPD", MockCupsPPD)

    np = get_dummy_gui()
    np.auto_driver = "driverless:ipp://localhost:60000/ipp/print"
    np.cups._begin_operation = MagicMock()
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        mock_ppd_path = tf.name
    np.cups.getServerPPD = MagicMock(return_value=mock_ppd_path)

    real_get = newprinter.NewPrinterGUI.getNPPPD.__get__(np)
    result = real_get()
    np.cups._begin_operation.assert_called_with("fetching PPD")
    np.cups.getServerPPD.assert_called_with("driverless:ipp://localhost:60000/ipp/print")

    assert isinstance(result, MockCupsPPD)

def test_driverless_installable_options_reached(monkeypatch):

    monkeypatch.setattr(cups, "PPD", MockCupsPPD)

    np = get_dummy_gui()
    np.getNPPPD = MagicMock(return_value=MockCupsPPD({}))
    np.exactdrivermatch = True
    np.dialog_mode = 'printer'
    np.remotecupsqueue = False
    np.founddownloadabledrivers = False
    np.rbtnNPDownloadableDriverSearch = MagicMock()
    np.rbtnNPDownloadableDriverSearch.get_active.return_value = False
    np.fillNPInstallableOptions = MagicMock()
    np._selectDeviceForInstallation = MagicMock()
    np.makeNameUnique = MagicMock(return_value="printer")
    np.entNPName = MagicMock()
    np.entNPDescription = MagicMock()
    np.entNPLocation = MagicMock()
    np.entNPDriver = MagicMock()
    np.btnNPApply = MagicMock()
    np.btnNPForward = MagicMock()
    np.btnNPBack = MagicMock()

    real_stage = newprinter.NewPrinterGUI.nextNPTab.__get__(np)
    np.ntbkNewPrinter = MagicMock()

    np.ntbkNewPrinter.get_current_page.return_value = 1
    np._handlePrinterInstallationMode = MagicMock(return_value=1)

    real_stage(1)

    np.getNPPPD.assert_called_once()
    np.fillNPInstallableOptions.assert_called_once()

    np._loadPPDsForDevice.assert_not_called()

def test_searching_spinner_visible_during_driverless_validation():
    """Verify that the searching spinner remains visible while nextNPTab executes."""
    np = get_dummy_gui()

    loader = MagicMock()
    loader._jockey_has_answered = False
    loader.get_error.return_value = None
    loader.get_ppds.return_value = {"driverless:foo": {}}
    loader.get_ppdsmatch_result.return_value = {}

    # We want to intercept nextNPTab and check if the spinner has been hidden yet.
    spinner_states = []

    def mock_hide():
        spinner_states.append("hidden")
    np._hide_searching_spinner = mock_hide

    def mock_nextNPTab(step=1):
        if "hidden" not in spinner_states:
            spinner_states.append("visible")
        else:
            spinner_states.append("already_hidden")

    np.nextNPTab = mock_nextNPTab
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = np.PAGE_DESCRIBE_PRINTER
    np._set_driver_ppd_loading = MagicMock()

    np.on_ppdsloader_finished_next(loader)

    assert "visible" in spinner_states, "Spinner was hidden before nextNPTab finished"
    assert "hidden" in spinner_states, "Spinner was not hidden eventually"
    assert spinner_states == ["visible", "hidden"], "Unexpected sequence of events"

def test_broken_driverless_getnpppd_returns_none_on_runtime_error(monkeypatch):
    """When cups.PPD() raises RuntimeError for a driverless PPD,
    getNPPPD() must return None (not the stale string)."""
    monkeypatch.setattr(cups, "PPD",
                        MagicMock(side_effect=RuntimeError("ppdOpenFile failed")))

    np = get_dummy_gui()
    np.auto_driver = "driverless:ipp://localhost:60000/ipp/print"
    np.cups._begin_operation = MagicMock()
    np.cups._end_operation = MagicMock()
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        mock_ppd_path = tf.name
    np.cups.getServerPPD = MagicMock(return_value=mock_ppd_path)

    real_get = newprinter.NewPrinterGUI.getNPPPD.__get__(np)
    result = real_get()

    assert result is None
    np.cups.getServerPPD.assert_called_with("driverless:ipp://localhost:60000/ipp/print")

def test_broken_driverless_getnpppd_returns_none_on_ipp_error(monkeypatch):
    """When getServerPPD raises cups.IPPError for a driverless PPD,
    getNPPPD() must return None."""
    monkeypatch.setattr(cups, "PPD", MockCupsPPD)

    np = get_dummy_gui()
    np.auto_driver = "driverless:ipp://localhost:60000/ipp/print"
    np.cups._begin_operation = MagicMock()
    np.cups._end_operation = MagicMock()
    np.cups.getServerPPD = MagicMock(side_effect=cups.IPPError(0, ""))

    real_get = newprinter.NewPrinterGUI.getNPPPD.__get__(np)
    result = real_get()

    assert result is None

def test_broken_driverless_triggers_legacy_fallback():
    """When driverless PPD fetch fails in nextNPTab, device.driverless
    should be set to False and _handlePrinterInstallationMode should
    be called to trigger the legacy PPD catalog load."""
    np = get_dummy_gui()
    np.getNPPPD = MagicMock(return_value=None)
    np.exactdrivermatch = True
    np.dialog_mode = 'printer'
    np.remotecupsqueue = False
    np.founddownloadabledrivers = False
    np.rbtnNPDownloadableDriverSearch = MagicMock()
    np.rbtnNPDownloadableDriverSearch.get_active.return_value = False
    np.fillNPInstallableOptions = MagicMock()
    np._selectDeviceForInstallation = MagicMock()
    np.makeNameUnique = MagicMock(return_value="printer")
    np.entNPName = MagicMock()
    np.entNPDescription = MagicMock()
    np.entNPLocation = MagicMock()
    np.entNPDriver = MagicMock()
    np.btnNPApply = MagicMock()
    np.btnNPForward = MagicMock()
    np.btnNPBack = MagicMock()

    real_stage = newprinter.NewPrinterGUI.nextNPTab.__get__(np)
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = 1
    original_mode = MagicMock(
        return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    np._handlePrinterInstallationMode = MagicMock(
        side_effect=[newprinter.NewPrinterGUI.INSTALL_RESULT_DONE,
                     newprinter.NewPrinterGUI.INSTALL_RESULT_OPS_PENDING])

    assert np.device.driverless is True

    real_stage(1)

    assert np.device.driverless is False
    assert np._handlePrinterInstallationMode.call_count == 2
    np.btnNPForward.set_sensitive.assert_called_with(False)
    np.fillNPInstallableOptions.assert_not_called()

def test_non_driverless_ppd_failure_preserves_string(monkeypatch):
    """For non-driverless PPD strings, RuntimeError in cups.PPD()
    should NOT set ppd to None — the existing server-side fallback
    must be preserved."""
    monkeypatch.setattr(cups, "PPD",
                        MagicMock(side_effect=RuntimeError("ppdOpenFile failed")))

    np = get_dummy_gui()
    np.device.driverless = False
    np.ppds = MagicMock()
    np.rbtnNPFoomatic = MagicMock()
    np.rbtnNPFoomatic.get_active.return_value = True
    np.founddownloadableppd = False
    np.installed_driver_files = []
    np.tvNPDrivers = MagicMock()
    selection_mock = MagicMock()
    iter_mock = MagicMock()
    model_mock = MagicMock()
    model_mock.get_path.return_value = [0]
    selection_mock.get_selected.return_value = (model_mock, iter_mock)
    np.tvNPDrivers.get_selection.return_value = selection_mock
    np.NPDrivers = ["foomatic:HP-LaserJet-pxlmono.ppd"]
    np.cups._begin_operation = MagicMock()
    np.cups._end_operation = MagicMock()
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        mock_ppd_path = tf.name
    np.cups.getServerPPD = MagicMock(return_value=mock_ppd_path)

    real_get = newprinter.NewPrinterGUI.getNPPPD.__get__(np)
    result = real_get()

    assert result == "foomatic:HP-LaserJet-pxlmono.ppd"

def test_search_uri_masking_broken_driverless():
    """Verify that a broken driverless fallback masks its URI as None."""
    np = get_dummy_gui()
    np.device.driverless = False
    np.device._driverless_failed = True
    np.device.id = "MFG:A;MDL:B;"
    np.device.id_dict = {"MFG": "A", "MDL": "B", "DES": "", "CMD": []}
    np.device.uri = "ipp://localhost:60000/ipp/print"
    np.device.make_and_model = "A B"
    np.dialog_mode = 'printer'
    np.remotecupsqueue = False
    np.ppds = MagicMock()
    np.ppds.getPPDNamesFromDeviceID.return_value = {"mock_ppd": "exact"}
    np.ppds.orderPPDNamesByPreference.return_value = ["mock_ppd"]
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    real_install(None, 0, 0)

    np.ppds.getPPDNamesFromDeviceID.assert_called_with("A", "B", "", [], None, "A B")

def test_search_uri_normal_non_driverless():
    """Verify that a normal non-driverless IPP device passes its true URI."""
    np = get_dummy_gui()
    np.device.driverless = False
    np.device._driverless_failed = False
    np.device.id = "MFG:A;MDL:B;"
    np.device.id_dict = {"MFG": "A", "MDL": "B", "DES": "", "CMD": []}
    np.device.uri = "ipp://localhost:60000/ipp/print"
    np.device.make_and_model = "A B"
    np.dialog_mode = 'printer'
    np.remotecupsqueue = False
    np.ppds = MagicMock()
    np.ppds.getPPDNamesFromDeviceID.return_value = {"mock_ppd": "exact"}
    np.ppds.orderPPDNamesByPreference.return_value = ["mock_ppd"]
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    real_install(None, 0, 0)
    np.ppds.getPPDNamesFromDeviceID.assert_called_with("A", "B", "", [], "ipp://localhost:60000/ipp/print", "A B")

def test_search_uri_working_driverless():
    """Verify that a working driverless device bypasses legacy matching entirely."""
    np = get_dummy_gui()
    np.device.driverless = True
    np.device._driverless_failed = False
    np.device.uri = "ipp://localhost:60000/ipp/print"
    np.dialog_mode = 'printer'
    np.ppds = MagicMock()
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    real_install(None, 0, 0)
    np.ppds.getPPDNamesFromDeviceID.assert_not_called()

def test_network_broken_driverless_rejected():
    """Network broken driverless candidate is rejected and falls back."""
    np = get_dummy_gui()
    np.device.driverless = False
    np.device.uri = "dnssd://printer._ipp._tcp.local/"
    np.device.make_and_model = "A B"
    np.device.id_dict = {"MFG": "A", "MDL": "B", "DES": "", "CMD": []}
    np.device.id = "MFG:A;MDL:B;"
    np.installed_driver_files = []
    np.dialog_mode = 'printer'
    np.remotecupsqueue = False
    np.ppds = MagicMock()
    np.ppds.getPPDNamesFromDeviceID.return_value = {"driverless:dnssd://...": "exact", "other_ppd": "close"}
    np.ppds.orderPPDNamesByPreference.return_value = ["driverless:dnssd://...", "other_ppd"]

    np._validateDriverlessPPD = MagicMock(return_value=None)
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    np.searchedfordriverpackages = False
    np.exactdrivermatch = True # Pre-set to verify it gets explicitly forced to False
    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    result = real_install(None, 0, 0)

    np._validateDriverlessPPD.assert_called_with("driverless:dnssd://...")
    np._installPrinterOrSearchForDriver.assert_called_with(None, None, None, 0, 0)
    assert result == newprinter.NewPrinterGUI.INSTALL_RESULT_DONE

    assert np.device.driverless is False
    assert np.device._driverless_failed is True
    assert np.exactdrivermatch is False
    assert np.id_matched_ppdnames == []
    assert np.searchedfordriverpackages is True
    assert not hasattr(np, '_broken_driverless_ppds')

def test_network_broken_driverless_no_alternative():
    """Network broken driverless with no alternative behaves as no matching PPD."""
    np = get_dummy_gui()
    np.searchedfordriverpackages = False
    np.device.driverless = False
    np.device.uri = "dnssd://printer._ipp._tcp.local/"
    np.device.make_and_model = "A B"
    np.device.id_dict = {"MFG": "A", "MDL": "B", "DES": "", "CMD": []}
    np.device.id = "MFG:A;MDL:B;"
    np.installed_driver_files = []
    np.dialog_mode = 'printer'
    np.remotecupsqueue = False
    np.ppds = MagicMock()
    np.ppds.getPPDNamesFromDeviceID.return_value = {"driverless:dnssd://...": "exact"}
    np.ppds.orderPPDNamesByPreference.return_value = ["driverless:dnssd://..."]

    np._validateDriverlessPPD = MagicMock(return_value=None)
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    result = real_install(None, 0, 0)

    # B. If all candidates are removed, ppdname=None, status=None
    # exactdrivermatch remains False, and it continues to manual fallback
    np._installPrinterOrSearchForDriver.assert_called_with(None, None, None, 0, 0)
    assert result == newprinter.NewPrinterGUI.INSTALL_RESULT_DONE

    assert np.device.driverless is False
    assert np.device._driverless_failed is True
    assert np.searchedfordriverpackages is True
    assert not hasattr(np, '_broken_driverless_ppds')

def test_usb_broken_driverless_fallback():
    """USB/ipp-usb broken driverless enters manual fallback without re-loading PPDs."""
    np = get_dummy_gui()
    np.device.driverless = True
    np.device.uri = "ipp://localhost:60000/ipp/print"
    np._validateDriverlessPPD = MagicMock(return_value=None)
    np._loadPPDsForDevice = MagicMock()
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    result = real_install(None, 0, 0)

    assert result == newprinter.NewPrinterGUI.INSTALL_RESULT_DONE
    assert np.device.driverless is False
    assert np.device._driverless_failed is True
    assert np.searchedfordriverpackages is True
    assert np.exactdrivermatch is False
    np._loadPPDsForDevice.assert_not_called()

def test_working_driverless_cached():
    """Working driverless PPD is cached and not fetched twice."""
    np = get_dummy_gui()
    np.device.driverless = True
    np.device.uri = "ipp://localhost:60000/ipp/print"
    np.ppds = None
    np.auto_driver = "driverless:ipp://localhost:60000/ipp/print"
    mock_ppd = MagicMock()
    np._cached_driverless_ppd = mock_ppd

    np.cups = MagicMock()
    real_get = newprinter.NewPrinterGUI.getNPPPD.__get__(np)
    result = real_get()

    assert result == mock_ppd
    np.cups.getServerPPD.assert_not_called()
    assert getattr(np, '_cached_driverless_ppd', None) is None

def test_fillDriverList_excludes_broken_driverless_ppds(monkeypatch):
    """Verify fillDriverList excludes driverless PPDs when _driverless_failed is True."""
    np = get_dummy_gui()
    np.device.make_and_model = "A B"
    np.device.id_dict = {"MFG": "A", "MDL": "B"}
    np.installed_driver_files = []
    np.auto_driver = None
    np.recommended_model_selected = False

    np.device._driverless_failed = True

    np.ppds = MagicMock()
    np.ppds.getInfoFromModel.return_value = {
        "driverless:dnssd://...": {"ppd-make-and-model": "Broken Xerox, Fax, driverless"},
        "other_ppd": {"ppd-make-and-model": "Other Driver"}
    }
    np.ppds.orderPPDNamesByPreference.return_value = ["driverless:dnssd://...", "other_ppd"]

    def get_info(name):
        return np.ppds.getInfoFromModel.return_value[name]
    np.ppds.getInfoFromPPDName.side_effect = get_info

    np.tvNPDrivers = MagicMock()
    mock_model = MagicMock()
    np.tvNPDrivers.get_model.return_value = mock_model

    real_fill = newprinter.NewPrinterGUI.fillDriverList.__get__(np)
    real_fill("A", "B")

    assert "driverless:dnssd://..." not in np.NPDrivers

    assert "other_ppd" in np.NPDrivers
    assert np.NPDrivers == ["other_ppd"]
    appended_strings = [args[0][0] for args, kwargs in mock_model.append.call_args_list]
    assert not any("Broken Xerox" in s for s in appended_strings)
    assert any("Other Driver" in s for s in appended_strings)

def test_ipp_connection_labels():
    """Verify that IPP connection labels distinguish IPP and IPP over USB using dnssdresolve,
    and preserve DNS-SD LPD and AppSocket labels."""
    np = get_dummy_gui()
    np.device_selected = 0
    np.tvNPDeviceURIs = MagicMock()
    np.expNPDeviceURIs = MagicMock()
    np.lblNPDeviceDescription = MagicMock()
    np.ntbkNPType = MagicMock()
    np.new_printer_device_tabs = {}
    np.PAGE_SELECT_DEVICE = 1
    np.PAGE_DESCRIBE_PRINTER = 2

    mock_widget = MagicMock()
    mock_widget.get_cursor.return_value = ("0", 0)
    mock_model = MagicMock()
    mock_widget.get_model.return_value = mock_model
    mock_model.get_iter.return_value = "iter"

    mock_physicaldevice = MagicMock()
    mock_model.get_value.return_value = mock_physicaldevice

    dev_dnssd_net = cupshelpers.Device("dnssd://printer._ipp._tcp.local/", **{'device-info': 'Network Printer'})
    dev_dnssd_net.address = '192.168.1.20'

    dev_usb_v4 = cupshelpers.Device("ipp://printer%20(USB)._ipp._tcp.local/", **{'device-info': 'ipp-usb (driverless)'})
    dev_usb_v4.address = '127.0.0.1'

    dev_usb_v6 = cupshelpers.Device("ipp://printer%20(USB)._ipp._tcp.local/", **{'device-info': 'ipp-usb (driverless)'})
    dev_usb_v6.address = '::1'

    dev_dnssd_lpd = cupshelpers.Device("dnssd://printer._printer._tcp.local/", **{'device-info': 'Network LPD Printer'})
    dev_dnssd_lpd.address = '192.168.1.30'

    dev_dnssd_socket = cupshelpers.Device("dnssd://printer._pdl-datastream._tcp.local/", **{'device-info': 'Network Socket Printer'})
    dev_dnssd_socket.address = '192.168.1.40'

    dev_net = cupshelpers.Device("ipp://printer.example.com/", **{'device-info': 'Network Printer'})
    dev_net.address = '192.168.1.50'
    dev_net_driverless = cupshelpers.Device("ipp://printer._ipp._tcp.local/", **{'device-info': 'Network Printer (driverless)'})
    dev_net_driverless.address = '192.168.1.10'

    mock_physicaldevice.get_devices.return_value = [
        dev_dnssd_net, dev_usb_v4, dev_usb_v6, dev_dnssd_lpd, dev_dnssd_socket, dev_net, dev_net_driverless
    ]

    np.on_tvNPDevices_cursor_changed(mock_widget)

    assert dev_dnssd_net.menuentry == "IPP"

    assert dev_usb_v4.menuentry == "IPP over USB"
    assert getattr(dev_usb_v4, 'driverless', False) is True
    assert dev_usb_v6.menuentry == "IPP over USB"
    assert getattr(dev_usb_v6, 'driverless', False) is True

    assert dev_dnssd_lpd.menuentry == 'LPD/LPR (queue "")'

    assert dev_dnssd_socket.menuentry == "AppSocket/HP JetDirect"

    assert dev_net.menuentry == "IPP"
    assert not getattr(dev_net, 'driverless', False)
    assert dev_net_driverless.menuentry == "IPP"
    assert getattr(dev_net_driverless, 'driverless', False) is True


def test_ipps_network_device_connection_label():
    np = get_dummy_gui()
    np.device_selected = 0
    np.tvNPDeviceURIs = MagicMock()
    np.expNPDeviceURIs = MagicMock()
    np.lblNPDeviceDescription = MagicMock()
    np.ntbkNPType = MagicMock()
    np.new_printer_device_tabs = {}
    np.PAGE_SELECT_DEVICE = 1
    np.PAGE_DESCRIBE_PRINTER = 2

    mock_widget = MagicMock()
    mock_widget.get_cursor.return_value = ("0", 0)
    mock_model = MagicMock()
    mock_widget.get_model.return_value = mock_model
    mock_model.get_iter.return_value = "iter"

    mock_physicaldevice = MagicMock()
    mock_model.get_value.return_value = mock_physicaldevice

    dev_ipps = cupshelpers.Device(
        "ipps://Broken%20Xerox%20B235%20MFP._ipps._tcp.local",
        **{'device-info': 'Broken Xerox B235 MFP (driverless)'}
    )
    mock_physicaldevice.get_devices.return_value = [dev_ipps]

    np.on_tvNPDevices_cursor_changed(mock_widget)

    np.expNPDeviceURIs.show_all.assert_called_once()
    np.expNPDeviceURIs.hide.assert_not_called()

    assert dev_ipps.menuentry == "IPP with TLS security (recommended)"
    assert getattr(dev_ipps, 'driverless', False) is True


def test_dnssd_protocol_suffix_detection():
    assert newprinter.PhysicalDevice._protocol_from_uri("dnssd://printer._ipp._tcp.local/") == "ipp"
    assert newprinter.PhysicalDevice._protocol_from_uri("dnssd://printer._ipps._tcp.local/") == "ipps"
    assert newprinter.PhysicalDevice._protocol_from_uri("dnssd://printer._printer._tcp.local/") == "lpd"
    assert newprinter.PhysicalDevice._protocol_from_uri("dnssd://printer._pdl-datastream._tcp.local/") == "socket"
    assert newprinter.PhysicalDevice._protocol_from_uri("dnssd://PRINTER._IPP._TCP.LOCAL/") == "ipp"
    assert newprinter.PhysicalDevice._protocol_from_uri("dnssd://PRINTER._IPPS._TCP.LOCAL./") == "ipps"
    assert newprinter.PhysicalDevice._protocol_from_uri("dnssd://printer._ippXYZ._tcp.local/") is None
    assert newprinter.PhysicalDevice._protocol_from_uri("dnssd://printer._ippsXYZ._tcp.local/") is None
    assert newprinter.PhysicalDevice._protocol_from_uri("dnssd://printer._ipp_test._tcp.local/") is None
    assert newprinter.PhysicalDevice._protocol_from_uri("dnssd://printer.example.com/") is None
    assert newprinter.PhysicalDevice._protocol_from_uri("dnssd://192.168.1.100/") is None
    assert newprinter.PhysicalDevice._protocol_from_uri(None) is None
    assert newprinter.PhysicalDevice._protocol_from_uri("") is None


def test_ipp_and_ipps_peer_connection_labels():
    np = get_dummy_gui()
    np.device_selected = 0
    np.tvNPDeviceURIs = MagicMock()
    np.expNPDeviceURIs = MagicMock()
    np.lblNPDeviceDescription = MagicMock()
    np.ntbkNPType = MagicMock()
    np.new_printer_device_tabs = {}
    np.PAGE_SELECT_DEVICE = 1
    np.PAGE_DESCRIBE_PRINTER = 2

    mock_widget = MagicMock()
    mock_widget.get_cursor.return_value = ("0", 0)
    mock_model = MagicMock()
    mock_widget.get_model.return_value = mock_model
    mock_model.get_iter.return_value = "iter"

    mock_physicaldevice = MagicMock()
    mock_model.get_value.return_value = mock_physicaldevice

    dev_ipp = cupshelpers.Device("dnssd://printer._ipp._tcp.local/", **{'device-info': 'Printer'})
    dev_ipps = cupshelpers.Device("ipps://printer._ipps._tcp.local/", **{'device-info': 'Printer (driverless)'})
    dev_usb_ipp = cupshelpers.Device("ipp://printer%20(USB)._ipp._tcp.local/", **{'device-info': 'ipp-usb'})
    dev_usb_ipp.address = '127.0.0.1'
    dev_usb_ipps = cupshelpers.Device("ipps://printer%20(USB)._ipp._tcp.local/", **{'device-info': 'ipp-usb'})
    dev_usb_ipps.address = '127.0.0.1'

    mock_physicaldevice.get_devices.return_value = [dev_ipp, dev_ipps, dev_usb_ipp, dev_usb_ipps]

    np.on_tvNPDevices_cursor_changed(mock_widget)

    assert dev_ipps.menuentry == "IPP with TLS security (recommended)"
    assert dev_ipp.menuentry == "IPP"
    assert dev_usb_ipp.menuentry == "IPP over USB"
    assert dev_usb_ipps.menuentry == "IPP over USB"


def test_broken_driverless_skips_openprinting(monkeypatch):
    """Broken driverless fallback skips remote OpenPrinting query."""
    np = get_dummy_gui()
    np.searchedfordriverpackages = False
    np.installed_driver_files = []
    np.device.driverless = False
    np.device._driverless_failed = True
    np.device.id = "MFG:Xerox;MDL:B235;"
    np.device.uri = "dnssd://Xerox%20B235._ipp._tcp.local/"
    np.ppds = MagicMock()
    np.ppds.getPPDNamesFromDeviceID.return_value = {}
    np.ppds.orderPPDNamesByPreference.return_value = []
    np.fillMakeList = MagicMock()

    mock_opreq_cls = MagicMock()
    monkeypatch.setattr(newprinter, "OpenPrintingRequest", mock_opreq_cls)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    result = real_install(np.device.id, 0, 0)

    assert np.searchedfordriverpackages is True
    mock_opreq_cls.assert_not_called()
    assert getattr(np, 'opreq', None) is None
    np.fillMakeList.assert_called_once()
    assert result == newprinter.NewPrinterGUI.INSTALL_RESULT_DONE


def test_normal_printer_searches_openprinting_when_no_match(monkeypatch):
    """Normal printer without driver match still queries OpenPrinting."""
    np = get_dummy_gui()
    np.searchedfordriverpackages = False
    np.installed_driver_files = []
    np.device.driverless = False
    np.device._driverless_failed = False
    np.device.id = "MFG:TestMFG;MDL:TestMDL;"
    np.device.uri = "usb://TestMFG/TestMDL"
    np.ppds = MagicMock()
    np.ppds.getPPDNamesFromDeviceID.return_value = {}
    np.ppds.orderPPDNamesByPreference.return_value = []
    np.fillMakeList = MagicMock()
    np._show_searching_spinner = MagicMock()

    mock_opreq_instance = MagicMock()
    mock_opreq_cls = MagicMock(return_value=mock_opreq_instance)
    monkeypatch.setattr(newprinter, "OpenPrintingRequest", mock_opreq_cls)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    result = real_install(np.device.id, 0, 0)

    assert np.searchedfordriverpackages is True
    mock_opreq_cls.assert_called_once()
    mock_opreq_instance.searchPrinters.assert_called_once_with(np.device.id)
    np.fillMakeList.assert_not_called()
    assert result == newprinter.NewPrinterGUI.INSTALL_RESULT_OPS_PENDING


def test_network_broken_driverless_probe_failure_sets_flags_and_skips_packagekit():
    """When driverless PPD validation fails, flags are set immediately and driverless mode is abandoned."""
    np = get_dummy_gui()
    np.device.driverless = True
    np.device.uri = "dnssd://Xerox%20B235._ipp._tcp.local/"
    np.device.id = "MFG:Xerox;MDL:B235;"
    np.searchedfordriverpackages = False
    np._validateDriverlessPPD = MagicMock(return_value=None)
    np._loadPPDsForDevice = MagicMock()
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    result = real_install(np.device.id, 0, 0)

    assert result == newprinter.NewPrinterGUI.INSTALL_RESULT_DONE
    assert np.device.driverless is False
    assert np.device._driverless_failed is True
    assert np.searchedfordriverpackages is True
    assert np.exactdrivermatch is False
    np._loadPPDsForDevice.assert_not_called()


def test_broken_driverless_guard_prevents_openprinting_even_if_reset(monkeypatch):
    """Even if searchedfordriverpackages is reset to False, _driverless_failed=True prevents OpenPrinting."""
    np = get_dummy_gui()
    np.searchedfordriverpackages = False
    np.device.driverless = False
    np.device._driverless_failed = True
    np.dialog_mode = "printer"
    np.ppds = MagicMock()
    np.fillMakeList = MagicMock()

    mock_opreq_cls = MagicMock()
    monkeypatch.setattr(newprinter, "OpenPrintingRequest", mock_opreq_cls)

    real_search = newprinter.NewPrinterGUI._installPrinterOrSearchForDriver.__get__(np)
    result = real_search("MFG:Xerox;MDL:B235;", None, None, 0, 0)

    mock_opreq_cls.assert_not_called()
    assert getattr(np, 'opreq', None) is None
    np.fillMakeList.assert_called_once()
    assert result == newprinter.NewPrinterGUI.INSTALL_RESULT_DONE


def test_ppdsloader_with_none_device_id_skips_packagekit_and_queries_cups():
    """Passing device_id=None to PPDsLoader skips PackageKit and directly queries CUPS."""
    import ppdsloader
    loader = ppdsloader.PPDsLoader(device_id=None, device_uri="dnssd://Xerox%20B235._ipp._tcp.local/")
    loader._query_packagekit = MagicMock()
    loader._query_cups = MagicMock()

    loader.run()

    loader._query_packagekit.assert_not_called()
    loader._query_cups.assert_called_once()


def test_choose_driver_button_visible_for_driverless():
    np = get_dummy_gui()
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = newprinter.NewPrinterGUI.PAGE_DESCRIBE_PRINTER
    np.dialog_mode = "printer"
    np.btnNPBack = MagicMock()
    np.btnNPForward = MagicMock()
    np.btnNPApply = MagicMock()
    np.btnNPChooseDriver = MagicMock()
    np.entNPName = MagicMock()
    np.entNPName.get_text.return_value = "TestPrinter"
    np.printers = {}
    np.ppd = "driverless:ipp://localhost:60000/ipp/print"
    np.device.driverless = True

    newprinter.NewPrinterGUI.setNPButtons(np)

    np.btnNPChooseDriver.show.assert_called_once()
    np.btnNPChooseDriver.hide.assert_not_called()


def test_choose_driver_button_visible_for_non_driverless():
    np = get_dummy_gui()
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = newprinter.NewPrinterGUI.PAGE_DESCRIBE_PRINTER
    np.dialog_mode = "printer"
    np.btnNPBack = MagicMock()
    np.btnNPForward = MagicMock()
    np.btnNPApply = MagicMock()
    np.btnNPChooseDriver = MagicMock()
    np.entNPName = MagicMock()
    np.entNPName.get_text.return_value = "TestPrinter"
    np.printers = {}
    np.ppd = "foomatic:HP-LaserJet_4_Plus-hpijs.ppd"
    np.device.driverless = False

    newprinter.NewPrinterGUI.setNPButtons(np)

    np.btnNPChooseDriver.show.assert_called_once()
    np.btnNPChooseDriver.hide.assert_not_called()


def test_clicking_choose_driver_button_enters_manual_workflow():
    np = get_dummy_gui()
    np.dialog_mode = "duplicate"
    np.device.driverless = True
    np.exactdrivermatch = True
    np.ppds = MagicMock()
    np.ntbkNewPrinter = MagicMock()
    np.rbtnNPFoomatic = MagicMock()
    np.on_rbtnNPFoomatic_toggled = MagicMock()
    np.nextNPTab = MagicMock()
    np._loadPPDsForDevice = MagicMock()
    np._ensure_driver_selection_spinner = MagicMock(return_value=True)
    np._driver_selection_stack = MagicMock()
    np._driver_selection_spinner = MagicMock()
    np.ntbkPPDSource = MagicMock()

    newprinter.NewPrinterGUI.on_btnNPChooseDriver_clicked(np, None)

    assert np.device.driverless is True
    assert np.duplicate_driver_selection is True
    assert np._getPagesOrderForDialogMode() == [
        np.PAGE_SELECT_INSTALL_METHOD,
        np.PAGE_CHOOSE_DRIVER_FROM_DB,
        np.PAGE_INSTALLABLE_OPTIONS,
        np.PAGE_DESCRIBE_PRINTER,
    ]
    assert np.exactdrivermatch is False
    assert np.searchedfordriverpackages is True
    np._driver_selection_stack.set_visible_child_name.assert_any_call("loading")
    np._driver_selection_stack.set_visible_child_name.assert_any_call("content")
    np._driver_selection_spinner.start.assert_called_once()
    np._driver_selection_spinner.stop.assert_called_once()
    np._loadPPDsForDevice.assert_not_called()
    np.ntbkNewPrinter.set_current_page.assert_called_with(newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD)
    np.rbtnNPFoomatic.set_active.assert_called_with(True)
    np.on_rbtnNPFoomatic_toggled.assert_called_with(np.rbtnNPFoomatic)
    np.nextNPTab.assert_called_with(step=0)


def test_choose_driver_triggers_ppd_load_when_ppds_none():
    np = get_dummy_gui()
    np.ppds = None
    np.device.driverless = False
    np.dialog_mode = "printer"
    np._selectDeviceForInstallation = MagicMock()
    np._installHPScannerFilesIfNeeded = MagicMock()
    np._loadPPDsForDevice = MagicMock()

    result = newprinter.NewPrinterGUI._handlePrinterInstallationStage(
        np, newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD, 0
    )

    np._loadPPDsForDevice.assert_called_once()
    assert result == newprinter.NewPrinterGUI.INSTALL_RESULT_OPS_PENDING


def test_driverless_printer_subsequently_selects_non_driverless_driver(monkeypatch):
    """When on PAGE_SELECT_INSTALL_METHOD, driverless PPD is excluded from ppdnamelist,
    exactdrivermatch is False, and selecting a manual driver shows that driver and hides the button."""
    monkeypatch.setattr(cups, "PPD", MockCupsPPD)

    np = get_dummy_gui()
    np.ppds = MagicMock()
    fit = {
        "driverless:ipp://localhost:60000/ipp/print": "exact",
        "foomatic:HP-LaserJet": "exact",
    }
    np.ppds.getPPDNamesFromDeviceID.return_value = fit
    np.ppds.orderPPDNamesByPreference.return_value = [
        "driverless:ipp://localhost:60000/ipp/print",
        "foomatic:HP-LaserJet",
    ]
    np.ppds.getInfoFromPPDName.return_value = {
        "ppd-make-and-model": "HP LaserJet"
    }
    np.installed_driver_files = []
    np.fillDriverList = MagicMock()
    np.fillMakeList = MagicMock()
    np.device.driverless = False
    np.device.id = "MFG:HP;MDL:LaserJet;"
    np.device.id_dict = {"MFG": "HP", "MDL": "LaserJet", "DES": "", "CMD": []}
    np.device.make_and_model = "HP LaserJet"

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    res = real_install(np.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD, 0)

    assert np.auto_driver == "driverless:ipp://localhost:60000/ipp/print"
    assert np.exactdrivermatch is False
    np.fillMakeList.assert_called_once()
    assert res == newprinter.NewPrinterGUI.INSTALL_RESULT_DONE

    np.remotecupsqueue = False
    np.founddownloadabledrivers = False
    np.rbtnNPDownloadableDriverSearch = MagicMock()
    np.rbtnNPDownloadableDriverSearch.get_active.return_value = False
    np.rbtnNPFoomatic = MagicMock()
    np.rbtnNPFoomatic.get_active.return_value = True

    order = newprinter.NewPrinterGUI._getPagesOrderForDialogMode(np)
    assert newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD in order
    assert newprinter.NewPrinterGUI.PAGE_CHOOSE_DRIVER_FROM_DB in order

    np.ppd = "foomatic:HP-LaserJet"
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = newprinter.NewPrinterGUI.PAGE_DESCRIBE_PRINTER
    np.btnNPBack = MagicMock()
    np.btnNPForward = MagicMock()
    np.btnNPApply = MagicMock()
    np.btnNPChooseDriver = MagicMock()
    np.entNPName = MagicMock()
    np.entNPName.get_text.return_value = "HP_LaserJet"
    np.printers = {}

    newprinter.NewPrinterGUI.setNPButtons(np)
    np.btnNPChooseDriver.show.assert_called_once()
    np.btnNPChooseDriver.hide.assert_not_called()





def test_driverless_xerox_b235_button_visible_on_describe_page():
    """Real go-mfp Xerox B235 scenario: self.ppd is a cups.PPD object with
    cups-filters driverless NickName. btnNPChooseDriver must be visible on PAGE_DESCRIBE_PRINTER."""
    np = get_dummy_gui()
    np.ppd = MockCupsPPD({"NickName": "Xerox Xerox(R) B235 MFP, Fax, driverless, cups-filters 2.0.0"})
    np.device.driverless = False
    np.auto_driver = None
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = newprinter.NewPrinterGUI.PAGE_DESCRIBE_PRINTER
    np.btnNPBack = MagicMock()
    np.btnNPForward = MagicMock()
    np.btnNPApply = MagicMock()
    np.btnNPChooseDriver = MagicMock()
    np.entNPName = MagicMock()
    np.entNPName.get_text.return_value = "Broken_Xerox_B235"
    np.printers = {}

    newprinter.NewPrinterGUI.setNPButtons(np)
    np.btnNPChooseDriver.show.assert_called_once()
    np.btnNPChooseDriver.hide.assert_not_called()


def test_non_driverless_ppd_object_button_visible_on_describe_page():
    """When self.ppd is a cups.PPD object for a normal non-driverless driver,
    btnNPChooseDriver must remain visible on PAGE_DESCRIBE_PRINTER."""
    np = get_dummy_gui()
    np.ppd = MockCupsPPD({"NickName": "HP LaserJet 4 Plus, hpcups 3.21.2"})
    np.device.driverless = False
    np.auto_driver = None
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = newprinter.NewPrinterGUI.PAGE_DESCRIBE_PRINTER
    np.btnNPBack = MagicMock()
    np.btnNPForward = MagicMock()
    np.btnNPApply = MagicMock()
    np.btnNPChooseDriver = MagicMock()
    np.entNPName = MagicMock()
    np.entNPName.get_text.return_value = "HP_LaserJet_4"
    np.printers = {}

    newprinter.NewPrinterGUI.setNPButtons(np)
    np.btnNPChooseDriver.show.assert_called_once()
    np.btnNPChooseDriver.hide.assert_not_called()


def test_driverless_validation_success_sets_device_driverless_true():
    """When _validateDriverlessPPD succeeds, self.device.driverless should be set to True."""
    np = get_dummy_gui()
    np.ppds = MagicMock()
    np.ppds.getPPDNamesFromDeviceID.return_value = {"driverless:dnssd://...": "exact"}
    np.ppds.orderPPDNamesByPreference.return_value = ["driverless:dnssd://..."]
    np.installed_driver_files = []
    np.device.driverless = False
    np.device.id = "MFG:Xerox;MDL:B235;"
    np.device.id_dict = {"MFG": "Xerox", "MDL": "B235", "DES": "", "CMD": []}
    np.device.make_and_model = "Xerox B235"
    mock_ppd = MockCupsPPD({"NickName": "Xerox Xerox(R) B235 MFP, Fax, driverless, cups-filters 2.0.0"})
    np._validateDriverlessPPD = MagicMock(return_value=mock_ppd)
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    res = newprinter.NewPrinterGUI._installPrinterFromDeviceID(np, np.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1)

    assert res == newprinter.NewPrinterGUI.INSTALL_RESULT_DONE
    assert np.device.driverless is True
    assert np._cached_driverless_ppd == mock_ppd


def test_choose_driver_ppdsloader_completion_populates_makes_without_back_forward(monkeypatch):
    """When self.ppds is None on Forward from PAGE_SELECT_DEVICE, PPD loader starts.
    Upon loader completion for a broken driverless printer, it automatically continues
    and directs to Choose Driver (PAGE_SELECT_INSTALL_METHOD) with Make list populated."""
    import ppdsloader
    np = get_dummy_gui()
    np._loadPPDsForDevice = newprinter.NewPrinterGUI._loadPPDsForDevice.__get__(np)
    np._installPrinterFromDeviceID = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    np._selectDeviceForInstallation = newprinter.NewPrinterGUI._selectDeviceForInstallation.__get__(np)
    np._handlePrinterInstallationStage = newprinter.NewPrinterGUI._handlePrinterInstallationStage.__get__(np)
    np._handlePrinterInstallationMode = newprinter.NewPrinterGUI._handlePrinterInstallationMode.__get__(np)
    np._getPagesOrderForDialogMode = newprinter.NewPrinterGUI._getPagesOrderForDialogMode.__get__(np)
    np._validateDriverlessPPD = MagicMock(return_value=None)
    np.nextNPTab = newprinter.NewPrinterGUI.nextNPTab.__get__(np)
    np.getDeviceURI = newprinter.NewPrinterGUI.getDeviceURI.__get__(np)
    np.setNPButtons = MagicMock()
    np.NewPrinterWindow = MagicMock()
    np.dialog_mode = "printer"
    np.remotecupsqueue = False
    np.exactdrivermatch = True
    np.searchedfordriverpackages = False
    np.founddownloadabledrivers = False
    np.installed_driver_files = []
    np.devid = None
    np._host = "localhost"
    np._encryption = 0
    np.fetchDevices_conn = None
    np.printer_finder = None
    np.ppds = None
    np.ppdsloader = None
    np.options = {}
    np.opreq = None

    dev = MagicMock()
    dev.id = "MFG:Xerox;MDL:B235 MFP;"
    dev.id_dict = {"MFG": "Xerox", "MDL": "B235 MFP", "DES": "", "CMD": []}
    dev.make_and_model = "Xerox B235 MFP"
    dev.uri = "ipps://Broken%20Xerox%20B235%20MFP._ipps._tcp.local"
    dev.type = "ipps"
    dev.driverless = True
    dev._driverless_failed = False
    dev.device_class = "network"
    np.device = dev

    current_page = [newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE]
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.side_effect = lambda: current_page[0]
    np.ntbkNewPrinter.set_current_page.side_effect = lambda p: current_page.__setitem__(0, p)

    np.ntbkPPDSource = MagicMock()
    np.rbtnNPDownloadableDriverSearch = MagicMock()
    np.rbtnNPDownloadableDriverSearch.get_active.return_value = False
    np.rbtnNPFoomatic = MagicMock()
    np.rbtnNPFoomatic.get_active.return_value = True
    np.rbtnNPPPD = MagicMock()
    np.rbtnNPPPD.get_active.return_value = False
    np.filechooserPPD = MagicMock()
    np.filechooserPPD.get_filename.return_value = ""
    np.btnNPForward = MagicMock()
    np.btnNPBack = MagicMock()
    np.btnNPApply = MagicMock()
    np.tvNPMakes = MagicMock()
    np.tvNPDrivers = MagicMock()
    np.entNPTDevice = MagicMock()
    np.entNPTDevice.get_text.return_value = ""
    np.entNPDownloadableDriverSearch = MagicMock()
    np.cmbNPDownloadableDriverFoundPrinters = MagicMock()
    np.cbNPDownloadableDriverFoundDrivers = MagicMock()
    np.btnNPDownloadableDriverSearch = MagicMock()

    fill_make_called = []
    np.fillMakeList = MagicMock(side_effect=lambda: fill_make_called.append(True))

    mock_opreq_cls = MagicMock()
    monkeypatch.setattr(newprinter, "OpenPrintingRequest", mock_opreq_cls)
    monkeypatch.setattr(newprinter, "busy", MagicMock())
    monkeypatch.setattr(newprinter, "ready", MagicMock())

    loader_callbacks = {}
    class FakeLoader:
        def __init__(self, **kwargs):
            self._jockey_has_answered = False
            self.device_id = kwargs.get('device_id')
            self.device_uri = kwargs.get('device_uri')
        def connect(self, signal, cb):
            loader_callbacks[signal] = cb
        def run(self): pass
        def get_error(self): return None
        def get_ppds(self):
            mock_ppds = MagicMock()
            mock_ppds.findMatches.return_value = []
            mock_ppds.getPPDNamesFromDeviceID.return_value = {}
            mock_ppds.orderPPDNamesByPreference.return_value = []
            mock_ppds.getMakes.return_value = ["Generic", "HP", "Xerox"]
            return mock_ppds
        def get_ppdsmatch_result(self): return None
        def get_installed_files(self): return []
        def destroy(self): pass

    monkeypatch.setattr(ppdsloader, "PPDsLoader", FakeLoader)

    np.btnNPChooseDriver = MagicMock()

    # 1. Forward clicked on PAGE_SELECT_DEVICE
    np.nextNPTab(step=1)

    # 2. PPDs were initially None: loader runs, page stays on PAGE_SELECT_DEVICE
    assert np.ppdsloader is not None
    assert fill_make_called == []
    assert current_page[0] == newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE

    # 3. Simulate PPD loader completion
    finished_cb = loader_callbacks['finished']
    newprinter.NewPrinterGUI.on_ppdsloader_finished_next(np, np.ppdsloader)

    # 4. Without any user Back/Forward action, page transitions to Choose Driver and Make list is populated
    assert fill_make_called == [True]
    assert np.auto_make == "Xerox"
    assert current_page[0] == newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD
    assert mock_opreq_cls.called is False
    assert np.device.uri == "ipps://Broken%20Xerox%20B235%20MFP._ipps._tcp.local"


def test_choose_driver_with_existing_ppds_populates_makes_immediately(monkeypatch):
    """When self.ppds is already loaded, clicking 'Choose a different driver...'
    immediately opens PAGE_SELECT_INSTALL_METHOD with the Makes list populated."""
    np = get_dummy_gui()
    np._loadPPDsForDevice = newprinter.NewPrinterGUI._loadPPDsForDevice.__get__(np)
    np._installPrinterFromDeviceID = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    np._selectDeviceForInstallation = newprinter.NewPrinterGUI._selectDeviceForInstallation.__get__(np)
    np._handlePrinterInstallationStage = newprinter.NewPrinterGUI._handlePrinterInstallationStage.__get__(np)
    np._handlePrinterInstallationMode = newprinter.NewPrinterGUI._handlePrinterInstallationMode.__get__(np)
    np._getPagesOrderForDialogMode = newprinter.NewPrinterGUI._getPagesOrderForDialogMode.__get__(np)
    np.nextNPTab = newprinter.NewPrinterGUI.nextNPTab.__get__(np)
    np.getDeviceURI = newprinter.NewPrinterGUI.getDeviceURI.__get__(np)
    np.setNPButtons = MagicMock()
    np.NewPrinterWindow = MagicMock()
    np.dialog_mode = "printer"
    np.remotecupsqueue = False
    np.exactdrivermatch = True
    np.searchedfordriverpackages = False
    np.founddownloadabledrivers = False
    np.installed_driver_files = []
    np.devid = None
    np._host = "localhost"
    np._encryption = 0
    np.fetchDevices_conn = None
    np.printer_finder = None
    np.ppdsloader = None
    np.options = {}
    np.opreq = None

    mock_ppds = MagicMock()
    mock_ppds.findMatches.return_value = []
    mock_ppds.getPPDNamesFromDeviceID.return_value = {}
    mock_ppds.orderPPDNamesByPreference.return_value = []
    mock_ppds.getMakes.return_value = ["Generic", "HP", "Xerox"]
    np.ppds = mock_ppds

    dev = MagicMock()
    dev.id = "MFG:Xerox;MDL:B235 MFP;"
    dev.id_dict = {"MFG": "Xerox", "MDL": "B235 MFP", "DES": "", "CMD": []}
    dev.make_and_model = "Xerox B235 MFP"
    dev.uri = "ipps://Broken%20Xerox%20B235%20MFP._ipps._tcp.local"
    dev.type = "ipps"
    dev.driverless = True
    dev._driverless_failed = False
    dev.device_class = "network"
    np.device = dev

    current_page = [newprinter.NewPrinterGUI.PAGE_DESCRIBE_PRINTER]
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.side_effect = lambda: current_page[0]
    np.ntbkNewPrinter.set_current_page.side_effect = lambda p: current_page.__setitem__(0, p)

    np.ntbkPPDSource = MagicMock()
    np.rbtnNPDownloadableDriverSearch = MagicMock()
    np.rbtnNPDownloadableDriverSearch.get_active.return_value = False
    np.rbtnNPFoomatic = MagicMock()
    np.rbtnNPFoomatic.get_active.return_value = True
    np.rbtnNPPPD = MagicMock()
    np.rbtnNPPPD.get_active.return_value = False
    np.filechooserPPD = MagicMock()
    np.filechooserPPD.get_filename.return_value = ""
    np.btnNPForward = MagicMock()
    np.btnNPBack = MagicMock()
    np.btnNPApply = MagicMock()
    np.tvNPMakes = MagicMock()
    np.tvNPDrivers = MagicMock()
    np.entNPTDevice = MagicMock()
    np.entNPTDevice.get_text.return_value = ""
    np.entNPDownloadableDriverSearch = MagicMock()
    np.cmbNPDownloadableDriverFoundPrinters = MagicMock()
    np.cbNPDownloadableDriverFoundDrivers = MagicMock()
    np.btnNPDownloadableDriverSearch = MagicMock()

    fill_make_called = []
    np.fillMakeList = MagicMock(side_effect=lambda: fill_make_called.append(True))

    mock_opreq_cls = MagicMock()
    monkeypatch.setattr(newprinter, "OpenPrintingRequest", mock_opreq_cls)
    monkeypatch.setattr(newprinter, "busy", MagicMock())
    monkeypatch.setattr(newprinter, "ready", MagicMock())

    np.btnNPChooseDriver = MagicMock()

    newprinter.NewPrinterGUI.on_btnNPChooseDriver_clicked(np, MagicMock())

    # PPDs already exist: no loader is started, button not disabled, directly transitions and populates
    assert np.ppdsloader is None
    np.btnNPChooseDriver.set_sensitive.assert_not_called()
    assert fill_make_called == [True]
    assert np.auto_make == "Xerox"
    assert current_page[0] == newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD
    assert mock_opreq_cls.called is False
    assert np.device.uri == "ipps://Broken%20Xerox%20B235%20MFP._ipps._tcp.local"


def test_state_machine_case1_working_driverless(monkeypatch):
    """CASE 1: Working driverless printer:
    Given driverless candidate, driverless PPD validation succeeds, self.ppds is None:
    - Forward starts PPD catalog loader (INSTALL_RESULT_OPS_PENDING)
    - After PPD loading completes, driverless PPD validation succeeds
    - driverless remains enabled
    - workflow reaches Describe Printer
    - driverless driver is selected
    - Choose Driver button is visible on Describe Printer
    """
    np = get_dummy_gui()
    np._installPrinterFromDeviceID = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    np._installPrinterOrSearchForDriver = newprinter.NewPrinterGUI._installPrinterOrSearchForDriver.__get__(np)
    np._loadPPDsForDevice = MagicMock()
    np._installHPScannerFilesIfNeeded = MagicMock()
    np._selectDeviceForInstallation = MagicMock()
    np.device.uri = "ipp://printer.local/ipp/print"
    np.device.driverless = True
    np.device._driverless_failed = False
    np.ppds = None

    mock_ppd = MockCupsPPD({"NickName": "Driverless Xerox Printer"})
    np._validateDriverlessPPD = MagicMock(return_value=mock_ppd)

    # 1. Forward clicked on PAGE_SELECT_DEVICE starts PPD loading
    res = newprinter.NewPrinterGUI._handlePrinterInstallationStage(
        np, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1
    )
    np._loadPPDsForDevice.assert_called_once()
    assert res == newprinter.NewPrinterGUI.INSTALL_RESULT_OPS_PENDING

    # 2. Simulate PPD loading completion
    mock_ppds = MagicMock()
    mock_ppds.getMakes.return_value = ["Generic", "HP", "Xerox"]
    np.ppds = mock_ppds
    np.fillDriverList = MagicMock()
    np.fillMakeList = MagicMock()

    # Second run of stage after PPDs loaded
    res2 = newprinter.NewPrinterGUI._handlePrinterInstallationStage(
        np, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1
    )
    assert res2 == newprinter.NewPrinterGUI.INSTALL_RESULT_DONE

    # Driverless remains enabled and driverless driver selected
    assert np.device.driverless is True
    assert np.exactdrivermatch is True
    assert np.auto_driver == "driverless:ipp://printer.local/ipp/print"

    # In dialog mode 'printer', with exactdrivermatch=True, order reaches PAGE_DESCRIBE_PRINTER
    order = newprinter.NewPrinterGUI._getPagesOrderForDialogMode(np)
    assert order == [
        newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE,
        newprinter.NewPrinterGUI.PAGE_INSTALLABLE_OPTIONS,
        newprinter.NewPrinterGUI.PAGE_DESCRIBE_PRINTER,
    ]

    # Verify Choose Driver button is visible on Describe Printer
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = newprinter.NewPrinterGUI.PAGE_DESCRIBE_PRINTER
    np.dialog_mode = "printer"
    np.btnNPBack = MagicMock()
    np.btnNPForward = MagicMock()
    np.btnNPApply = MagicMock()
    np.btnNPChooseDriver = MagicMock()
    np.entNPName = MagicMock()
    np.entNPName.get_text.return_value = "TestPrinter"
    np.printers = {}
    np.ppd = "driverless:ipp://printer.local/ipp/print"

    newprinter.NewPrinterGUI.setNPButtons(np)
    np.btnNPChooseDriver.show.assert_called_once()


def test_state_machine_case2_normal_non_driverless():
    """CASE 2: Normal non-driverless printer:
    Given normal printer, self.ppds is None:
    - Forward on PAGE_SELECT_DEVICE starts PPD catalog loader (INSTALL_RESULT_OPS_PENDING)
    - After PPD loading completes, driverless capability validation is not used
    - exactdrivermatch is False, so workflow directs to Choose Driver (PAGE_SELECT_INSTALL_METHOD)
    - Makes list is populated
    """
    np = get_dummy_gui()
    np._installPrinterFromDeviceID = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    np._installPrinterOrSearchForDriver = newprinter.NewPrinterGUI._installPrinterOrSearchForDriver.__get__(np)
    np._loadPPDsForDevice = MagicMock()
    np._installHPScannerFilesIfNeeded = MagicMock()
    np._selectDeviceForInstallation = MagicMock()
    np.device.uri = "socket://192.168.1.50"
    np.device.driverless = False
    np.device._driverless_failed = False
    np.ppds = None

    # 1. Forward clicked on PAGE_SELECT_DEVICE
    res = newprinter.NewPrinterGUI._handlePrinterInstallationStage(
        np, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1
    )

    # Assert PPD loader is started and operations are pending
    np._loadPPDsForDevice.assert_called_once()
    assert res == newprinter.NewPrinterGUI.INSTALL_RESULT_OPS_PENDING

    # 2. Simulate PPD loading completion
    mock_ppds = MagicMock()
    mock_ppds.getMakes.return_value = ["Generic", "HP"]
    mock_ppds.getPPDNamesFromDeviceID.return_value = {"foomatic:HP-Generic": "exact"}
    mock_ppds.orderPPDNamesByPreference.return_value = ["foomatic:HP-Generic"]
    mock_ppds.getInfoFromPPDName.return_value = {"ppd-make-and-model": "HP Generic"}
    np.ppds = mock_ppds
    np.fillDriverList = MagicMock()
    np.fillMakeList = MagicMock()

    res2 = newprinter.NewPrinterGUI._handlePrinterInstallationStage(
        np, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1
    )
    assert res2 == newprinter.NewPrinterGUI.INSTALL_RESULT_DONE
    assert np.exactdrivermatch is False
    np.fillMakeList.assert_called_once()

    order = newprinter.NewPrinterGUI._getPagesOrderForDialogMode(np)
    assert order == [
        newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE,
        newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD,
        newprinter.NewPrinterGUI.PAGE_CHOOSE_DRIVER_FROM_DB,
        newprinter.NewPrinterGUI.PAGE_INSTALLABLE_OPTIONS,
        newprinter.NewPrinterGUI.PAGE_DESCRIBE_PRINTER,
    ]
    assert order[order.index(newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE) + 1] == \
        newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD


def test_state_machine_case3_broken_driverless():
    """CASE 3: Broken driverless printer:
    Given driverless candidate, self.ppds is None:
    - Forward on PAGE_SELECT_DEVICE starts PPD catalog loader (INSTALL_RESULT_OPS_PENDING)
    - After PPD loading completes, driverless PPD validation fails:
      - driverless is disabled (device.driverless = False, device._driverless_failed = True, searchedfordriverpackages = True)
      - broken driverless URI is NOT selected as driver
      - OpenPrinting is NOT queried
      - workflow goes to Choose Driver (PAGE_SELECT_INSTALL_METHOD)
      - Makes list is populated
    """
    np = get_dummy_gui()
    np._installPrinterFromDeviceID = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    np._installPrinterOrSearchForDriver = newprinter.NewPrinterGUI._installPrinterOrSearchForDriver.__get__(np)
    np._loadPPDsForDevice = MagicMock()
    np._installHPScannerFilesIfNeeded = MagicMock()
    np._selectDeviceForInstallation = MagicMock()
    np.device.uri = "ipps://broken-xerox._ipps._tcp.local"
    np.device.id = "MFG:Xerox;MDL:B235 MFP;"
    np.device.id_dict = {"MFG": "Xerox", "MDL": "B235 MFP", "DES": "", "CMD": []}
    np.device.make_and_model = "Xerox B235 MFP"
    np.device.driverless = True
    np.ppds = None
    np._validateDriverlessPPD = MagicMock(return_value=None)

    # 1. Forward clicked on PAGE_SELECT_DEVICE starts PPD loading
    res = newprinter.NewPrinterGUI._handlePrinterInstallationStage(
        np, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1
    )
    np._loadPPDsForDevice.assert_called_once()
    assert res == newprinter.NewPrinterGUI.INSTALL_RESULT_OPS_PENDING

    # 2. Simulate PPD loading completion
    mock_ppds = MagicMock()
    mock_ppds.getMakes.return_value = ["Generic", "Xerox"]
    mock_ppds.getPPDNamesFromDeviceID.return_value = {
        "driverless:ipps://broken-xerox._ipps._tcp.local": "exact",
        "foomatic:Xerox-Fallback": "close",
    }
    mock_ppds.orderPPDNamesByPreference.return_value = [
        "driverless:ipps://broken-xerox._ipps._tcp.local",
        "foomatic:Xerox-Fallback",
    ]
    np.ppds = mock_ppds
    np.fillDriverList = MagicMock()
    np.fillMakeList = MagicMock()

    # Second run of stage: driverless validation fails
    res2 = newprinter.NewPrinterGUI._handlePrinterInstallationStage(
        np, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1
    )
    assert res2 == newprinter.NewPrinterGUI.INSTALL_RESULT_DONE
    assert np.device.driverless is False
    assert np.device._driverless_failed is True
    assert np.searchedfordriverpackages is True
    assert np.exactdrivermatch is False
    assert np.auto_driver != "driverless:ipps://broken-xerox._ipps._tcp.local"
    np.fillMakeList.assert_called_once()

    order = newprinter.NewPrinterGUI._getPagesOrderForDialogMode(np)
    assert order == [
        newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE,
        newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD,
        newprinter.NewPrinterGUI.PAGE_CHOOSE_DRIVER_FROM_DB,
        newprinter.NewPrinterGUI.PAGE_INSTALLABLE_OPTIONS,
        newprinter.NewPrinterGUI.PAGE_DESCRIBE_PRINTER,
    ]
    assert order[order.index(newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE) + 1] == \
        newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD


def test_state_machine_case4_choose_different_driver_with_ppds_available():
    """CASE 4: Choose different driver with PPDs available:
    Given Describe Printer, self.ppds is already populated.
    Click "Choose a different driver...":
    - driverless is disabled
    - manual selection mode is entered
    - PAGE_SELECT_INSTALL_METHOD is reached
    - Makes are populated
    - no PPD loader is started
    """
    np = get_dummy_gui()
    np._loadPPDsForDevice = MagicMock()
    np.device.driverless = True
    np.exactdrivermatch = True
    mock_ppds = MagicMock()
    mock_ppds.getMakes.return_value = ["Generic", "HP", "Xerox"]
    np.ppds = mock_ppds

    current_page = [newprinter.NewPrinterGUI.PAGE_DESCRIBE_PRINTER]
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.side_effect = lambda: current_page[0]
    np.ntbkNewPrinter.set_current_page.side_effect = lambda p: current_page.__setitem__(0, p)
    np.rbtnNPFoomatic = MagicMock()
    np.on_rbtnNPFoomatic_toggled = MagicMock()
    fill_make_called = []
    np.fillMakeList = MagicMock(side_effect=lambda: fill_make_called.append(True))
    np.nextNPTab = MagicMock(side_effect=lambda step=1: fill_make_called.append(True))
    np.btnNPChooseDriver = MagicMock()

    newprinter.NewPrinterGUI.on_btnNPChooseDriver_clicked(np, MagicMock())

    assert np.device.driverless is False
    assert np.exactdrivermatch is False
    assert np.searchedfordriverpackages is True
    assert current_page[0] == newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD
    np._loadPPDsForDevice.assert_not_called()
    assert np.btnNPChooseDriver.set_sensitive.called is False
    assert len(fill_make_called) > 0


def test_state_machine_case5_choose_different_driver_after_legacy_fallback():
    """CASE 5: Choose different driver after legacy fallback:
    Given Broken driverless printer, PPD catalog already loaded, Describe Printer.
    Click "Choose a different driver...":
    - manual driver-selection workflow opens
    - Makes are populated
    - no second PPD loader is started
    """
    np = get_dummy_gui()
    np._loadPPDsForDevice = MagicMock()
    np.device.driverless = False
    np.device._driverless_failed = True
    np.exactdrivermatch = False
    mock_ppds = MagicMock()
    mock_ppds.getMakes.return_value = ["Generic", "HP", "Xerox"]
    np.ppds = mock_ppds
    np.ppdsloader = None

    current_page = [newprinter.NewPrinterGUI.PAGE_DESCRIBE_PRINTER]
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.side_effect = lambda: current_page[0]
    np.ntbkNewPrinter.set_current_page.side_effect = lambda p: current_page.__setitem__(0, p)
    np.rbtnNPFoomatic = MagicMock()
    np.on_rbtnNPFoomatic_toggled = MagicMock()
    fill_make_called = []
    np.nextNPTab = MagicMock(side_effect=lambda step=1: fill_make_called.append(True))
    np.btnNPChooseDriver = MagicMock()

    newprinter.NewPrinterGUI.on_btnNPChooseDriver_clicked(np, MagicMock())

    assert np.device.driverless is False
    assert np.searchedfordriverpackages is True
    assert current_page[0] == newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD
    np._loadPPDsForDevice.assert_not_called()
    assert np.ppdsloader is None
    assert len(fill_make_called) > 0


def test_ppdsloader_separates_normal_and_driverless_ppds():
    """1. Verify ppdsloader.PPDsLoader calls getPPDs2 without exclude_schemes and separates normal and driverless PPDs."""
    import ppdsloader
    mock_conn = MagicMock()
    loader = ppdsloader.PPDsLoader()
    loader._cups_connect_reply(mock_conn, None)
    mock_conn.getPPDs2.assert_called_once()
    assert mock_conn.getPPDs2.call_args[1].get("exclude_schemes") is None

    cups_result = {
        "foomatic:HP-LaserJet.ppd": {
            "ppd-make-and-model": ["HP LaserJet"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["HP"],
        },
        "driverless:ipps://Xerox%20B235._ipps._tcp.local/": {
            "ppd-make-and-model": ["Xerox B235 MFP, driverless, cups-filters 2.0.0"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["Xerox"],
            "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;"],
        },
        "driverless-fax:ipps://Xerox%20B235%20Fax._ipps._tcp.local/": {
            "ppd-make-and-model": ["Xerox B235 Fax, driverless, cups-filters 2.0.0"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["Xerox"],
        }
    }
    loader._cups_reply(mock_conn, cups_result)
    assert "foomatic:HP-LaserJet.ppd" in loader.get_ppds().ppds
    assert "driverless:ipps://Xerox%20B235._ipps._tcp.local/" not in loader.get_ppds().ppds
    assert "driverless-fax:ipps://Xerox%20B235%20Fax._ipps._tcp.local/" not in loader.get_ppds().ppds

    driverless = loader.get_driverless_ppds()
    assert "driverless:ipps://Xerox%20B235._ipps._tcp.local/" in driverless
    assert "driverless-fax:ipps://Xerox%20B235%20Fax._ipps._tcp.local/" in driverless
    assert driverless["driverless:ipps://Xerox%20B235._ipps._tcp.local/"] == cups_result["driverless:ipps://Xerox%20B235._ipps._tcp.local/"]


def test_scp_dbus_service_no_exclude_schemes():
    """1b. Verify scp-dbus-service FetchedPPDs calls getPPDs2 without exclude_schemes."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("scp_dbus_service", "scp-dbus-service.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mock_conn = MagicMock()
    f = mod.FetchedPPDs(mock_conn, "en")
    f.run()
    mock_conn.getPPDs2.assert_called_once()
    assert mock_conn.getPPDs2.call_args[1].get("exclude_schemes") is None


def test_broken_driverless_printer_no_catalog_entry():
    """2. A broken driverless printer:
       - driverless validation fails
       - no driverless:* entry is added to self.ppds
       - driverless does not appear as a selectable catalog driver
    """
    np = get_dummy_gui()
    np.device = cupshelpers.Device("ipp://broken-printer.local/ipp/print", **{"device-info": "driverless"})
    np.device.driverless = True
    np.ppds = cupshelpers.ppds.PPDs({
        "foomatic:sample.ppd": {
            "ppd-make-and-model": ["Sample Printer"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["Sample"],
            "ppd-device-id": [""],
        }
    })
    np._validateDriverlessPPD = MagicMock(return_value=None)
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    real_install(None, 0, 1)

    assert np.device.driverless is False
    assert np.device._driverless_failed is True
    assert not any(k.startswith("driverless:") for k in np.ppds.ppds.keys())
    assert "Generic" not in np.ppds.getMakes()

    np.tvNPDrivers = MagicMock()
    mock_model = MagicMock()
    np.tvNPDrivers.get_model.return_value = mock_model
    real_fill = newprinter.NewPrinterGUI.fillDriverList.__get__(np)
    real_fill("Generic", "Driverless IPP")
    assert not any(p.startswith("driverless:") for p in np.NPDrivers)
    assert np.NPDrivers == []

    real_fill("Sample", "Printer")
    assert np.NPDrivers == ["foomatic:sample.ppd"]


def test_working_driverless_printer_catalog_entry_and_indexes():
    """3. A working driverless printer:
       - validation succeeds
       - exactly its current driverless:<URI> entry is added from saved driverless_ppds
       - the entry has the real printer identity metadata returned by CUPS
       - lazy indexes are invalidated/rebuilt correctly
    """
    uri = "ipp://working-printer.local/ipp/print"
    np = get_dummy_gui()
    np.device = cupshelpers.Device(
        uri,
        **{
            "device-info": "driverless",
            "device-id": "MFG:Xerox;MDL:B235 MFP;CMD:PCLM,POSTSCRIPT;",
            "device-make-and-model": "Xerox B235 MFP",
        }
    )
    np.device.driverless = True
    np.ppds = cupshelpers.ppds.PPDs({})
    np.ppds.makes = {"StaleMake": {}}
    np.ppds.ids = {"stale": {}}
    expected_entry = {
        "ppd-make-and-model": ["Xerox B235 MFP, driverless, cups-filters 2.0.0"],
        "ppd-natural-language": ["en"],
        "ppd-make": ["Xerox"],
        "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;CMD:PCLM,POSTSCRIPT;"],
        "ppd-type": ["pdf"],
    }
    np.driverless_ppds = {
        f"driverless:{uri}": expected_entry
    }
    mock_ppd = MagicMock(spec=cups.PPD)
    mock_ppd.findAttr.return_value = None
    np._validateDriverlessPPD = MagicMock(return_value=mock_ppd)
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    real_install(None, 0, 1)

    expected_key = f"driverless:{uri}"
    assert expected_key in np.ppds.ppds
    assert len([k for k in np.ppds.ppds if k.startswith("driverless:")]) == 1
    entry = np.ppds.ppds[expected_key]
    assert entry == expected_entry
    assert np._cached_driverless_ppd == mock_ppd
    assert np.ppds.makes is None
    assert np.ppds.ids is None

    assert "Xerox" in np.ppds.getMakes()
    assert "B235 MFP" in np.ppds.getModels("Xerox")


def test_legacy_printer_flow_unchanged():
    """4. A normal legacy printer:
       - no driverless validation is attempted
       - existing PPD matching remains unchanged
    """
    np = get_dummy_gui()
    np.device = cupshelpers.Device("usb://HP/LaserJet%201200", **{"device-id": "MFG:HP;MDL:LaserJet 1200;"})
    np.device.driverless = False
    mock_ppds = MagicMock()
    mock_ppds.getPPDNamesFromDeviceID.return_value = {"foomatic:HP-LaserJet_1200.ppd": "exact"}
    mock_ppds.orderPPDNamesByPreference.return_value = ["foomatic:HP-LaserJet_1200.ppd"]
    np.ppds = mock_ppds
    np._validateDriverlessPPD = MagicMock()
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    real_install("MFG:HP;MDL:LaserJet 1200;", 0, 1)

    np._validateDriverlessPPD.assert_not_called()
    assert np.id_matched_ppdnames == ["foomatic:HP-LaserJet_1200.ppd"]


def test_driverless_fax_never_added_to_catalog():
    """5. driverless-fax is never re-added to catalog."""
    np = get_dummy_gui()
    np.ppds = cupshelpers.ppds.PPDs({})
    np.driverless_ppds = {
        "driverless-fax:ipps://fax-device.local/": {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox Fax"],
        }
    }
    np._add_validated_driverless_ppd_to_catalog("driverless-fax:ipps://fax-device.local/")
    assert len(np.ppds.ppds) == 0


@pytest.mark.parametrize("uri", [
    "ipp://localhost:60000/ipp/print",
    "ipps://OfficeJet._ipps._tcp.local/",
])
def test_driverless_ipp_over_usb_and_network_ipps(uri):
    """6. Existing driverless behavior for working IPP-over-USB and network IPP/IPPS printers continues to work."""
    np = get_dummy_gui()
    np.device = cupshelpers.Device(uri, **{"device-info": "driverless"})
    np.device.driverless = True
    np.ppds = cupshelpers.ppds.PPDs({})
    expected_entry = {
        "ppd-make-and-model": ["HP OfficeJet, driverless"],
        "ppd-natural-language": ["en"],
        "ppd-make": ["HP"],
        "ppd-device-id": ["MFG:HP;MDL:OfficeJet;"],
        "ppd-type": ["pdf"],
    }
    np.driverless_ppds = {
        f"driverless:{uri}": expected_entry
    }
    mock_ppd = MagicMock(spec=cups.PPD)
    np._validateDriverlessPPD = MagicMock(return_value=mock_ppd)
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    real_install(None, 0, 1)

    expected_key = f"driverless:{uri}"
    assert expected_key in np.ppds.ppds
    assert np._cached_driverless_ppd == mock_ppd
    np._installPrinterOrSearchForDriver.assert_called_with(None, expected_key, "exact", 0, 1)


def test_regression_catalog_entry_contains_real_printer_identity():
    """Requirement 6-A: Catalog entry preserves exact CUPS-returned driverless metadata."""
    uri = "ipp://Xerox(R)%20B235%20MFP%20(USB)._ipp._tcp.local/"
    np = get_dummy_gui()
    np.device = cupshelpers.Device(
        uri,
        **{
            "device-info": "driverless",
            "device-id": "MFG:Xerox(R);MDL:B235 MFP;CMD:PCLM,PCL,PJL,PDF,POSTSCRIPT,FWV,URF;",
            "device-make-and-model": "Xerox(R) B235 MFP",
        }
    )
    np.device.driverless = True
    np.ppds = cupshelpers.ppds.PPDs({})
    cups_entry = {
        "ppd-make": ["Xerox"],
        "ppd-make-and-model": ["Xerox B235 MFP, driverless, cups-filters 2.0.0"],
        "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;CMD:PCLM,PCL,PJL,PDF,POSTSCRIPT,FWV,URF;"],
        "ppd-type": ["pdf"],
        "ppd-natural-language": ["en"],
    }
    np.driverless_ppds = {
        f"driverless:{uri}": cups_entry
    }

    np._add_validated_driverless_ppd_to_catalog(f"driverless:{uri}")

    expected_key = f"driverless:{uri}"
    assert expected_key in np.ppds.ppds
    entry = np.ppds.ppds[expected_key]
    assert entry == cups_entry


def test_regression_get_ppd_names_from_device_id_matches_validated_driverless():
    """Requirement 6-B: getPPDNamesFromDeviceID() matches the validated driverless PPD."""
    uri = "ipp://Xerox(R)%20B235%20MFP%20(USB)._ipp._tcp.local/"
    ppdname = f"driverless:{uri}"
    entry = {
        "ppd-make-and-model": ["Xerox B235 MFP, driverless, cups-filters 1.28.17"],
        "ppd-natural-language": ["en"],
        "ppd-make": ["Xerox"],
        "ppd-device-id": ["MFG:Xerox(R);MDL:B235 MFP;CMD:PCLM,PCL,PJL,PDF,POSTSCRIPT,FWV,URF;"],
        "ppd-type": ["pdf"],
    }
    ppds = cupshelpers.ppds.PPDs({ppdname: entry})
    devid_dict = cupshelpers.parseDeviceID(entry["ppd-device-id"][0])

    fit = ppds.getPPDNamesFromDeviceID(
        devid_dict["MFG"],
        devid_dict["MDL"],
        devid_dict["DES"],
        devid_dict["CMD"],
        uri,
        "Xerox(R) B235 MFP"
    )
    assert ppdname in fit
    assert fit[ppdname] == cupshelpers.ppds.PPDs.FIT_EXACT_CMD


def test_regression_order_ppd_names_by_preference_puts_driverless_first():
    """Requirement 6-C: orderPPDNamesByPreference() puts driverless first according to preferreddrivers.xml."""
    driverless_ppd = "driverless:ipp://Xerox(R)%20B235%20MFP%20(USB)._ipp._tcp.local/"
    legacy_ppd = "postscript-hp:0/ppd/hplip/HP/hp-designjet_t920-postscript.ppd"
    generic_ps_ppd = "drv:///sample.drv/generic.ppd"

    catalog_dict = {
        driverless_ppd: {
            "ppd-make-and-model": ["Xerox B235 MFP, driverless"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["Xerox"],
            "ppd-device-id": ["MFG:Xerox(R);MDL:B235 MFP;CMD:PCLM,POSTSCRIPT;"],
            "ppd-type": ["pdf"],
        },
        legacy_ppd: {
            "ppd-make-and-model": ["HP DesignJet T920 Postscript"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["HP"],
            "ppd-device-id": ["MFG:HP;MDL:DesignJet T920;CMD:POSTSCRIPT;"],
            "ppd-type": ["postscript"],
        },
        generic_ps_ppd: {
            "ppd-make-and-model": ["Generic PostScript Printer"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["Generic"],
            "ppd-device-id": ["MFG:Generic;MDL:PostScript Printer;CMD:POSTSCRIPT;"],
            "ppd-type": ["postscript"],
        },
    }
    ppds = cupshelpers.ppds.PPDs(catalog_dict, xml_dir="xml")
    devid_dict = {"MFG": "Xerox(R)", "MDL": "B235 MFP", "DES": "", "CMD": ["PCLM", "POSTSCRIPT"]}
    fit = {
        driverless_ppd: cupshelpers.ppds.PPDs.FIT_EXACT_CMD,
        legacy_ppd: cupshelpers.ppds.PPDs.FIT_GENERIC,
        generic_ps_ppd: cupshelpers.ppds.PPDs.FIT_GENERIC,
    }
    ordered = ppds.orderPPDNamesByPreference(list(fit.keys()), [], devid=devid_dict, fit=fit)
    assert ordered[0] == driverless_ppd


def test_regression_xerox_b235_ipp_device_does_not_match_hp_designjet():
    uri = "ipp://Xerox(R)%20B235%20MFP%20(USB)._ipp._tcp.local/"
    driverless_ppd = f"driverless:{uri}"
    hp_designjet_ppd = "postscript-hp:0/ppd/hplip/HP/hp-designjet_t920-postscript.ppd"

    catalog_dict = {
        driverless_ppd: {
            "ppd-make-and-model": ["Xerox B235 MFP, driverless"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["Xerox"],
            "ppd-device-id": ["MFG:Xerox(R);MDL:B235 MFP;CMD:PCLM,PCL,PJL,PDF,POSTSCRIPT,FWV,URF;"],
            "ppd-type": ["pdf"],
        },
        hp_designjet_ppd: {
            "ppd-make-and-model": ["HP DesignJet T920 Postscript"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["HP"],
            "ppd-device-id": ["MFG:HP;MDL:DesignJet T920;CMD:POSTSCRIPT;"],
            "ppd-type": ["postscript"],
        },
    }
    ppds = cupshelpers.ppds.PPDs(catalog_dict, xml_dir="xml")

    np = get_dummy_gui()
    np.device = cupshelpers.Device(
        uri,
        **{
            "device-info": "driverless",
            "device-id": "MFG:Xerox(R);MDL:B235 MFP;CMD:PCLM,PCL,PJL,PDF,POSTSCRIPT,FWV,URF;",
            "device-make-and-model": "Xerox(R) B235 MFP",
        }
    )
    np.device.driverless = False
    np.ppds = ppds
    np.installed_driver_files = []
    np.fillDriverList = MagicMock()
    np.fillMakeList = MagicMock()
    np._validateDriverlessPPD = MagicMock(return_value=MagicMock(spec=cups.PPD))

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    res = real_install(np.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD, 0)

    assert hp_designjet_ppd not in np.id_matched_ppdnames
    assert np.auto_driver == driverless_ppd
    assert np.auto_make in ("Xerox", "Xerox(R)")
    assert np.auto_model == "B235 MFP"
    assert np.exactdrivermatch is False
    np.fillDriverList.assert_called_with(np.auto_make, "B235 MFP")


def test_regression_broken_driverless_validation_does_not_add_driverless_entry():
    """Requirement 6-E: Broken driverless validation does not add driverless entry."""
    uri = "ipp://Broken%20Xerox%20B235%20MFP._ipp._tcp.local/"
    np = get_dummy_gui()
    np.device = cupshelpers.Device(
        uri,
        **{
            "device-info": "driverless",
            "device-id": "MFG:Xerox(R);MDL:B235 MFP;CMD:PCLM,POSTSCRIPT;",
            "device-make-and-model": "Xerox(R) B235 MFP",
        }
    )
    np.device.driverless = True
    np.ppds = cupshelpers.ppds.PPDs({})
    np._validateDriverlessPPD = MagicMock(return_value=None)
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    real_install(None, 0, 1)

    assert len(np.ppds.ppds) == 0
    assert np.device._driverless_failed is True
    assert np.device.driverless is False
    assert np.id_matched_ppdnames == []
    np._installPrinterOrSearchForDriver.assert_called_with(None, None, None, 0, 1)


def test_regression_choose_driver_preserves_validated_driverless_and_strips_broken():
    """Requirement 6-F: 'Choose a different driver...' preserves the validated driverless
    option as recommended, but strips it if _driverless_failed is True."""
    uri = "ipp://Xerox%20B235._ipp._tcp.local/"
    driverless_ppd = f"driverless:{uri}"
    legacy_ppd = "foomatic:Generic-PostScript.ppd"

    np1 = get_dummy_gui()
    np1.device = cupshelpers.Device(
        uri,
        **{
            "device-id": "MFG:Xerox;MDL:B235 MFP;CMD:POSTSCRIPT;",
            "device-make-and-model": "Xerox B235 MFP",
        }
    )
    np1.device.driverless = False
    np1.device._driverless_failed = False
    np1.ppds = cupshelpers.ppds.PPDs({
        driverless_ppd: {
            "ppd-make-and-model": ["Xerox B235 MFP, driverless"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["Xerox"],
            "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;CMD:POSTSCRIPT;"],
            "ppd-type": ["pdf"],
        },
        legacy_ppd: {
            "ppd-make-and-model": ["Generic PostScript Printer"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["Generic"],
            "ppd-device-id": ["MFG:Generic;MDL:PostScript;CMD:POSTSCRIPT;"],
            "ppd-type": ["postscript"],
        },
    }, xml_dir="xml")
    np1.installed_driver_files = []
    np1.fillDriverList = MagicMock()
    np1.fillMakeList = MagicMock()
    np1._validateDriverlessPPD = MagicMock(return_value=MagicMock(spec=cups.PPD))

    install1 = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np1)
    install1(np1.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD, 0)

    assert driverless_ppd in np1.id_matched_ppdnames
    assert np1.id_matched_ppdnames[0] == driverless_ppd
    assert np1.auto_driver == driverless_ppd
    assert np1.auto_make == "Xerox"
    assert np1.auto_model == "B235 MFP"
    assert np1.exactdrivermatch is False

    np2 = get_dummy_gui()
    np2.device = cupshelpers.Device(
        uri,
        **{
            "device-id": "MFG:Xerox;MDL:B235 MFP;CMD:POSTSCRIPT;",
            "device-make-and-model": "Xerox B235 MFP",
        }
    )
    np2.device.driverless = False
    np2.device._driverless_failed = True
    np2.ppds = cupshelpers.ppds.PPDs({
        driverless_ppd: {
            "ppd-make-and-model": ["Xerox B235 MFP, driverless"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["Xerox"],
            "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;CMD:POSTSCRIPT;"],
            "ppd-type": ["pdf"],
        },
        legacy_ppd: {
            "ppd-make-and-model": ["Generic PostScript Printer"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["Generic"],
            "ppd-device-id": ["MFG:Generic;MDL:PostScript;CMD:POSTSCRIPT;"],
            "ppd-type": ["postscript"],
        },
    }, xml_dir="xml")
    np2.installed_driver_files = []
    np2.fillDriverList = MagicMock()
    np2.fillMakeList = MagicMock()

    install2 = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np2)
    install2(np2.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD, 0)

    assert driverless_ppd not in np2.id_matched_ppdnames
    assert np2.exactdrivermatch is False

def test_getNPPPD_explicit_legacy_override():
    np = get_dummy_gui()
    mock_ppd = MagicMock(spec=cups.PPD)
    np._cached_driverless_ppd = mock_ppd
    np._cached_driverless_ppd_name = "driverless:ipp://test"
    np.device = cupshelpers.Device("usb://test", **{"device-id": "MFG:HP;MDL:Test;", "device-make-and-model": "HP Test"})
    np.device.driverless = False
    np.founddownloadableppd = False

    np.rbtnNPFoomatic = MagicMock()
    np.rbtnNPFoomatic.get_active.return_value = True
    np.installed_driver_files = []

    legacy_ppd_str = "foomatic:HP/hp-designjet.ppd"
    np.NPDrivers = {0: legacy_ppd_str}

    mock_model = MagicMock()
    mock_iter = MagicMock()
    mock_model.get_path.return_value = (0,)

    np.tvNPDrivers = MagicMock()
    np.tvNPDrivers.get_selection.return_value.get_selected.return_value = (mock_model, mock_iter)

    result = np.getNPPPD()

    assert result == legacy_ppd_str
    assert result is not mock_ppd


def test_e2e_driverless_ppd_preserved_from_loader_to_catalog():
    """End-to-end test verifying that driverless PPD metadata comes purely from CUPS
    and is not reconstructed from device.id / device.make_and_model."""
    import ppdsloader
    mock_conn = MagicMock()
    loader = ppdsloader.PPDsLoader()

    cups_driverless_entry = {
        "ppd-make": ["Original CUPS Xerox"],
        "ppd-make-and-model": ["Original CUPS Xerox B235 MFP, driverless, cups-filters 2.0.0"],
        "ppd-device-id": ["MFG:Original CUPS Xerox;MDL:B235 MFP;CMD:PCLM,POSTSCRIPT;"],
        "ppd-type": ["pdf"],
        "ppd-natural-language": ["en"],
        "ppd-product": [""],
        "ppd-psversion": [""],
        "ppd-model-number": [0],
    }

    cups_result = {
        "foomatic:Generic-PostScript.ppd": {
            "ppd-make-and-model": ["Generic PostScript Printer"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["Generic"],
        },
        "driverless:ipps://Xerox%20B235._ipps._tcp.local/": cups_driverless_entry,
        "driverless-fax:ipps://Xerox%20B235%20Fax._ipps._tcp.local/": {
            "ppd-make-and-model": ["Xerox Fax, driverless"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["Xerox"],
        }
    }
    loader._cups_reply(mock_conn, cups_result)

    np = get_dummy_gui()
    np._getPPDs_reply(loader)

    # Catalog initially contains ONLY normal PPDs
    assert "foomatic:Generic-PostScript.ppd" in np.ppds.ppds
    assert "driverless:ipps://Xerox%20B235._ipps._tcp.local/" not in np.ppds.ppds
    assert "driverless-fax:ipps://Xerox%20B235%20Fax._ipps._tcp.local/" not in np.ppds.ppds

    # Device has different attributes (e.g. from IPP Get-Printer-Attributes firmware bug)
    uri = "ipps://Xerox%20B235._ipps._tcp.local/"
    np.device = cupshelpers.Device(
        uri,
        **{
            "device-info": "driverless",
            "device-id": "MFG:Inconsistent Firmware Xerox;MDL:Broken Firmware MDL;",
            "device-make-and-model": "Inconsistent Firmware Xerox Broken MDL",
        }
    )
    np.device.driverless = True

    # 1. Successful validation
    mock_cups_ppd = MagicMock(spec=cups.PPD)
    np._validateDriverlessPPD = MagicMock(return_value=mock_cups_ppd)
    np._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    real_install(None, 0, 1)

    expected_key = f"driverless:{uri}"
    assert expected_key in np.ppds.ppds
    saved_entry = np.ppds.ppds[expected_key]

    # Verify that the entry is EXACTLY what CUPS returned, not what device.id reported
    assert saved_entry == cups_driverless_entry
    assert saved_entry["ppd-make"] == ["Original CUPS Xerox"]
    assert saved_entry["ppd-make"] != ["Inconsistent Firmware Xerox"]

    # 2. Failed validation scenario
    np_broken = get_dummy_gui()
    loader_broken = ppdsloader.PPDsLoader()
    loader_broken._cups_reply(mock_conn, cups_result)
    np_broken._getPPDs_reply(loader_broken)

    np_broken.device = cupshelpers.Device(uri, **{"device-info": "driverless"})
    np_broken.device.driverless = True
    np_broken._validateDriverlessPPD = MagicMock(return_value=None)
    np_broken._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)

    real_install_broken = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np_broken)
    real_install_broken(None, 0, 1)

    assert expected_key not in np_broken.ppds.ppds
    assert np_broken.device._driverless_failed is True


def test_driverless_ppd_display_formatting():
    driverless_rec = "driverless:ipp://Xerox.local/"
    driverless_other = "driverless:ipp://Xerox2.local/"
    legacy_rec = "foomatic:Generic-PostScript.ppd"

    ppds = cupshelpers.ppds.PPDs({
        driverless_rec: {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox(R) B235 MFP, driverless, cups-filters 2.0.0"],
            "ppd-natural-language": ["en"],
            "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;"],
        },
        driverless_other: {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox(R) B235 MFP Alt, driverless"],
            "ppd-natural-language": ["en"],
            "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP Alt;"],
        },
        legacy_rec: {
            "ppd-make": ["Generic"],
            "ppd-make-and-model": ["Generic PostScript Printer"],
            "ppd-natural-language": ["en"],
            "ppd-device-id": ["MFG:Generic;MDL:PostScript;"],
        }
    })

    np = get_dummy_gui()
    np.device = cupshelpers.Device("ipp://Xerox.local/", **{"device-make-and-model": "Xerox(R) B235 MFP"})
    np.device.id_dict = {"MFG": "Xerox", "MDL": "B235 MFP"}
    np.recommended_model_selected = True
    np.id_matched_ppdnames = [driverless_rec, driverless_other]
    np.ppds = ppds
    np.auto_driver = None
    np.installed_driver_files = []

    model = Gtk.ListStore(str)
    np.tvNPDrivers = MagicMock()
    np.tvNPDrivers.get_model.return_value = model
    np.tvNPDrivers.get_selection.return_value.select_path = MagicMock()
    np.tvNPDrivers.scroll_to_cell = MagicMock()
    np.tvNPDrivers.columns_autosize = MagicMock()

    real_fill = newprinter.NewPrinterGUI.fillDriverList.__get__(np)
    real_fill("Xerox", "B235 MFP")

    rows = [r[0] for r in model]
    assert rows[0] == "Xerox(R) B235 MFP, driverless, cups-filters 2.0.0 (driverless, recommended)"
    assert rows[1] == "Xerox(R) B235 MFP Alt, driverless (driverless)"

    np.id_matched_ppdnames = [legacy_rec]
    model.clear()
    real_fill("Generic", "PostScript")
    rows_legacy = [r[0] for r in model]
    assert rows_legacy[0] == "Generic PostScript Printer [en] (recommended)"

    np.device.make_and_model = None
    np.auto_driver = driverless_rec
    model.clear()
    real_fill("Xerox(R)", "B235 MFP")
    rows_current = [r[0] for r in model]
    assert rows_current[0] == "Xerox(R) B235 MFP, driverless, cups-filters 2.0.0 (driverless, Current)"


def test_choose_different_driver_recommends_validated_driverless_printer():
    import ppdsloader
    mock_conn = MagicMock()
    loader = ppdsloader.PPDsLoader()

    working_uri = "ipp://Xerox-B235.local/"
    working_ppdname = f"driverless:{working_uri}"
    working_cups_entry = {
        "ppd-make": ["Xerox"],
        "ppd-make-and-model": ["Xerox(R) B235 MFP, driverless, cups-filters 2.0.0"],
        "ppd-device-id": ["MFG:Xerox;MDL:Xerox(R) B235 MFP;CMD:PCLM,POSTSCRIPT;"],
        "ppd-type": ["pdf"],
        "ppd-natural-language": ["en"],
    }

    broken_uri = "ipp://Broken-Xerox-B235.local/"
    broken_ppdname = f"driverless:{broken_uri}"
    broken_cups_entry = {
        "ppd-make": ["Xerox"],
        "ppd-make-and-model": ["Broken Xerox B235 MFP, driverless, cups-filters 2.0.0"],
        "ppd-device-id": ["MFG:Xerox;MDL:Broken B235;CMD:PCLM;"],
        "ppd-type": ["pdf"],
        "ppd-natural-language": ["en"],
    }

    hp_ppdname = "postscript-hp:0/ppd/hplip/HP/hp-designjet_t920-postscript.ppd"
    hp_entry = {
        "ppd-make": ["HP"],
        "ppd-make-and-model": ["HP DesignJet T920 Postscript"],
        "ppd-natural-language": ["en"],
        "ppd-device-id": ["MFG:HP;MDL:DesignJet T920;CMD:POSTSCRIPT;"],
        "ppd-type": ["postscript"],
    }

    generic_entry = {
        "ppd-make": ["Generic"],
        "ppd-make-and-model": ["Generic PostScript Printer"],
        "ppd-natural-language": ["en"],
        "ppd-device-id": ["MFG:Generic;MDL:PostScript;CMD:POSTSCRIPT;"],
        "ppd-type": ["postscript"],
    }

    cups_result = {
        working_ppdname: working_cups_entry,
        broken_ppdname: broken_cups_entry,
        hp_ppdname: hp_entry,
        "foomatic:Generic-PostScript.ppd": generic_entry,
    }

    loader._cups_reply(mock_conn, cups_result)

    np = get_dummy_gui()
    np.device = cupshelpers.Device(working_uri, **{
        "device-info": "driverless",
        "device-id": "MFG:Xerox;MDL:B235 MFP;CMD:POSTSCRIPT;",
        "device-make-and-model": "Xerox(R) B235 MFP",
    })
    np.device.driverless = True
    np.installed_driver_files = []
    np.searchedfordriverpackages = False
    np.exactdrivermatch = False
    np.id_matched_ppdnames = []
    np.auto_make = ""
    np.auto_model = ""
    np.auto_driver = None
    np.recommended_make_selected = False
    np.recommended_model_selected = False

    makes_model = Gtk.ListStore(str, str)
    np.tvNPMakes = MagicMock()
    np.tvNPMakes.get_model.return_value = makes_model
    np.tvNPMakes.get_cursor.return_value = (Gtk.TreePath.new_first(), None)

    np.tvNPModels = MagicMock()
    np.models_liststore = Gtk.ListStore(str, str)
    np.models_filter = np.models_liststore.filter_new()
    np.entryNPModelsSearch = MagicMock()
    np.entryNPModelsSearch.get_text.return_value = ""

    drivers_model = Gtk.ListStore(str)
    np.tvNPDrivers = MagicMock()
    np.tvNPDrivers.get_model.return_value = drivers_model
    np.tvNPDrivers.get_selection.return_value.select_path = MagicMock()
    np.tvNPDrivers.scroll_to_cell = MagicMock()
    np.tvNPDrivers.columns_autosize = MagicMock()

    np.entNPDownloadableDriverSearch = MagicMock()
    np.rbtnNPFoomatic = MagicMock()
    np.on_rbtnNPFoomatic_toggled = MagicMock()
    np.ntbkNewPrinter = MagicMock()

    np._getPPDs_reply(loader)
    assert working_ppdname not in np.ppds.ppds
    assert broken_ppdname not in np.ppds.ppds
    assert "foomatic:Generic-PostScript.ppd" in np.ppds.ppds

    mock_ppd = MagicMock(spec=cups.PPD)
    np._validateDriverlessPPD = MagicMock(side_effect=lambda name: mock_ppd if name == working_ppdname else None)

    install_func = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    install_func(np.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1)

    assert working_ppdname in np.ppds.ppds
    assert np.ppds.ppds[working_ppdname] == working_cups_entry
    assert np.auto_driver == working_ppdname
    assert np.auto_make in ("Xerox", "Xerox(R)")

    choose_driver_func = newprinter.NewPrinterGUI.on_btnNPChooseDriver_clicked.__get__(np)
    np.nextNPTab = MagicMock()
    choose_driver_func(None)

    assert np.device.driverless is False
    np.id_matched_ppdnames = []
    install_func(np.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD, 0)

    assert np.auto_driver == working_ppdname
    assert hp_ppdname not in np.id_matched_ppdnames
    assert np.auto_make in ("Xerox", "Xerox(R)")
    assert np.auto_model == "B235 MFP"

    np.fillMakeList()
    makes_rows = [r[0] for r in makes_model]

    assert "Xerox(R) B235 MFP (driverless, recommended)" in makes_rows
    assert not any("Generic" in r and "(recommended)" in r for r in makes_rows)

    np.NPMake = np.auto_make
    np.recommended_make_selected = True
    np.fillModelList()

    models_rows = [r[0] for r in np.models_liststore]
    assert "B235 MFP (recommended)" in models_rows

    np.recommended_model_selected = True
    np.fillDriverList(np.NPMake, np.auto_model)
    driver_rows = [r[0] for r in drivers_model]

    assert driver_rows[0] == "Xerox(R) B235 MFP, driverless, cups-filters 2.0.0 (driverless, recommended)"
    assert not any("Generic" in r and "(recommended)" in r for r in driver_rows)
    assert not any("HP" in r and "(recommended)" in r for r in driver_rows)

    np_broken = get_dummy_gui()
    np_broken.device = cupshelpers.Device(broken_uri, **{
        "device-info": "driverless",
        "device-id": "MFG:Xerox;MDL:Broken B235;CMD:PCLM;",
        "device-make-and-model": "Broken Xerox B235",
    })
    np_broken.device.driverless = True
    np_broken.installed_driver_files = []
    np_broken.searchedfordriverpackages = False
    np_broken._validateDriverlessPPD = MagicMock(return_value=None)
    np_broken._installPrinterOrSearchForDriver = MagicMock(return_value=newprinter.NewPrinterGUI.INSTALL_RESULT_DONE)
    np_broken._getPPDs_reply(loader)

    install_broken = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np_broken)
    install_broken(np_broken.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1)

    assert np_broken.device.driverless is False
    assert np_broken.device._driverless_failed is True
    assert broken_ppdname not in np_broken.ppds.ppds
    assert np_broken.id_matched_ppdnames == []

def test_legacy_recommended_labels():
    np = get_dummy_gui()
    np.device = cupshelpers.Device("usb://HP/LaserJet%201018", **{
        "device-id": "MFG:HP;MDL:LaserJet 1018;CMD:ZJS;",
        "device-make-and-model": "HP LaserJet 1018",
    })
    np.device.driverless = False
    np.auto_driver = "foomatic:HP-LaserJet_1018-foo.ppd"
    np.auto_make = "HP"
    np.auto_model = "LaserJet 1018"

    np.ppds = MagicMock(spec=cupshelpers.ppds.PPDs)
    np.ppds.getMakes.return_value = ["HP", "Epson"]
    np.ppds.getModels.return_value = ["LaserJet 1018", "LaserJet 1020"]

    makes_model = Gtk.ListStore(str, str)
    np.tvNPMakes = MagicMock()
    np.tvNPMakes.get_model.return_value = makes_model
    np.entNPDownloadableDriverSearch = MagicMock()

    np.fillMakeList()
    makes_rows = [r[0] for r in makes_model]

    assert "HP (recommended)" in makes_rows

    np.tvNPModels = MagicMock()
    np.models_liststore = Gtk.ListStore(str, str)
    np.models_filter = MagicMock()
    np.entryNPModelsSearch = MagicMock()
    np.entryNPModelsSearch.get_text.return_value = ""

    np.NPMake = "HP"
    np.fillModelList()
    models_rows = [r[0] for r in np.models_liststore]
    assert "LaserJet 1018 (recommended)" in models_rows

def test_driverless_uri_variations_trailing_slash_and_encoding():
    import ppdsloader
    mock_conn = MagicMock()
    loader = ppdsloader.PPDsLoader()

    cups_uri = "ipps://Xerox%28R%29%20B235%20MFP._ipps._tcp.local/"
    cups_ppdname = f"driverless:{cups_uri}"
    cups_entry = {
        "ppd-make": ["Xerox"],
        "ppd-make-and-model": ["Xerox(R) B235 MFP, driverless, cups-filters 2.0.0"],
        "ppd-device-id": ["MFG:Xerox;MDL:Xerox(R) B235 MFP;CMD:POSTSCRIPT;"],
        "ppd-type": ["pdf"],
        "ppd-natural-language": ["en"],
    }
    hp_fallback = "postscript-hp:0/ppd/hplip/HP/hp-designjet_t920-postscript.ppd"
    cups_result = {
        cups_ppdname: cups_entry,
        hp_fallback: {
            "ppd-make": ["HP"],
            "ppd-make-and-model": ["HP DesignJet T920 Postscript"],
            "ppd-device-id": ["MFG:HP;MDL:DesignJet T920;CMD:POSTSCRIPT;"],
            "ppd-type": ["postscript"],
            "ppd-natural-language": ["en"],
        },
    }
    loader._cups_reply(mock_conn, cups_result)

    device_uri = "ipps://Xerox(R)%20B235%20MFP._ipps._tcp.local"
    np = get_dummy_gui()
    np.device = cupshelpers.Device(device_uri, **{
        "device-info": "driverless",
        "device-id": "MFG:Xerox;MDL:B235 MFP;CMD:POSTSCRIPT;",
        "device-make-and-model": "Xerox(R) B235 MFP",
    })
    np.device.driverless = True
    np.installed_driver_files = []
    np.searchedfordriverpackages = False
    np.exactdrivermatch = False
    np.id_matched_ppdnames = []
    np.auto_make = ""
    np.auto_model = ""
    np.auto_driver = None
    np.fillDriverList = MagicMock()
    np.fillMakeList = MagicMock()
    np.rbtnNPFoomatic = MagicMock()
    np.on_rbtnNPFoomatic_toggled = MagicMock()
    np.ntbkNewPrinter = MagicMock()

    mock_ppd = MagicMock(spec=cups.PPD)
    np._validateDriverlessPPD = MagicMock(return_value=mock_ppd)

    np._getPPDs_reply(loader)
    install_func = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    install_func(np.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1)

    assert any(k.startswith("driverless:ipps://Xerox") for k in np.ppds.ppds)
    assert np.auto_driver.startswith("driverless:ipps://Xerox")

    choose_driver_func = newprinter.NewPrinterGUI.on_btnNPChooseDriver_clicked.__get__(np)
    np.nextNPTab = MagicMock()
    choose_driver_func(None)

    assert np.device.driverless is False
    np.id_matched_ppdnames = []
    install_func(np.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD, 0)

    assert np.auto_driver.startswith("driverless:ipps://Xerox")
    assert hp_fallback not in np.id_matched_ppdnames
    assert np.auto_make in ("Xerox", "Xerox(R)")
    assert np.auto_model == "B235 MFP"

def test_cached_driverless_ppd_survives_getNPPPD_clearing():
    import ppdsloader

    device_uri = "ipps://Xerox(R)%20B235%20MFP._ipps._tcp.local/"
    ppdname = f"driverless:{device_uri}"

    hp_ppdname = "postscript-hp:0/ppd/hplip/HP/hp-designjet_t920-postscript.ppd"
    hp_entry = {
        "ppd-make": ["HP"],
        "ppd-make-and-model": ["HP DesignJet T920 Postscript"],
        "ppd-natural-language": ["en"],
        "ppd-device-id": ["MFG:HP;MDL:DesignJet T920;CMD:POSTSCRIPT;"],
        "ppd-type": ["postscript"],
    }
    generic_entry = {
        "ppd-make": ["Generic"],
        "ppd-make-and-model": ["Generic PostScript Printer"],
        "ppd-natural-language": ["en"],
        "ppd-device-id": ["MFG:Generic;MDL:PostScript;CMD:POSTSCRIPT;"],
        "ppd-type": ["postscript"],
    }

    mock_conn = MagicMock()
    loader = ppdsloader.PPDsLoader()
    cups_result_no_driverless = {
        hp_ppdname: hp_entry,
        "foomatic:Generic-PostScript.ppd": generic_entry,
    }
    loader._cups_reply(mock_conn, cups_result_no_driverless)

    np = get_dummy_gui()
    np.device = cupshelpers.Device(device_uri, **{
        "device-info": "driverless",
        "device-id": "MFG:Xerox;MDL:Xerox(R) B235 MFP;CMD:PCLM,PS,PWGRaster;",
        "device-make-and-model": "Xerox(R) B235 MFP",
    })
    np.device.driverless = True
    np.installed_driver_files = []
    np.searchedfordriverpackages = False
    np.exactdrivermatch = False
    np.id_matched_ppdnames = []
    np.auto_make = ""
    np.auto_model = ""
    np.auto_driver = None
    np.recommended_make_selected = False
    np.recommended_model_selected = False
    np.fillDriverList = MagicMock()
    np.fillMakeList = MagicMock()
    np.rbtnNPFoomatic = MagicMock()
    np.on_rbtnNPFoomatic_toggled = MagicMock()
    np.ntbkNewPrinter = MagicMock()

    mock_ppd = MagicMock(spec=cups.PPD)
    mock_nickname = MagicMock()
    mock_nickname.value = "Xerox B235 MFP, driverless, 2.0.0"
    mock_manufacturer = MagicMock()
    mock_manufacturer.value = "Xerox"
    def mock_findAttr(name):
        if name == "NickName":
            return mock_nickname
        if name == "Manufacturer":
            return mock_manufacturer
        return None
    mock_ppd.findAttr = mock_findAttr
    np._validateDriverlessPPD = MagicMock(return_value=mock_ppd)

    np._getPPDs_reply(loader)
    assert np.driverless_ppds == {}

    install_func = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    install_func(np.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1)

    assert np._cached_driverless_ppd is mock_ppd
    assert np._cached_driverless_ppd_name == ppdname
    assert ppdname in np.ppds.ppds
    assert np.auto_driver == ppdname

    assert ppdname in np.driverless_ppds
    assert np.driverless_ppds[ppdname]["ppd-make-and-model"] == \
        "Xerox B235 MFP, driverless, 2.0.0"

    np._cached_driverless_ppd = None

    assert np._cached_driverless_ppd_name == ppdname

    np.device.driverless = False
    np.exactdrivermatch = False
    np.searchedfordriverpackages = True
    np.id_matched_ppdnames = []
    np.auto_make = ""
    np.auto_model = ""
    np.auto_driver = None

    install_func(np.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD, 0)

    assert np.auto_driver == ppdname
    assert hp_ppdname not in np.id_matched_ppdnames
    assert np.auto_make in ("Xerox", "Xerox(R)")

    assert np._cached_driverless_ppd is mock_ppd
def test_ppdsloader_packagekit_private_bus_disables_exit_on_disconnect_and_falls_back(monkeypatch):
    """Verify that PPDsLoader's PackageKit worker disables exit_on_disconnect on its private
    D-Bus connection, transfers the bus to the main thread callback where it is closed, and
    falls back to querying CUPS."""
    import ppdsloader
    import dbus
    import threading
    from gi.repository import GLib

    loader = ppdsloader.PPDsLoader(device_id="MFG:Test;MDL:Printer;", device_uri="ipp://test/ipp/print")
    loader._gpk_device_id = "MFG:Test;MDL:Printer;"
    loader._query_cups = MagicMock()

    mock_bus = MagicMock()
    monkeypatch.setattr(dbus, "SessionBus", MagicMock(return_value=mock_bus))

    mock_proxy = MagicMock()
    mock_proxy.InstallPrinterDrivers.side_effect = dbus.exceptions.DBusException("AppArmor blocked")
    monkeypatch.setattr(dbus, "Interface", MagicMock(return_value=mock_proxy))

    idle_add_mock = MagicMock(side_effect=lambda func, *args: func(*args))
    monkeypatch.setattr(threading, "Thread", lambda target, daemon=True: MagicMock(start=target))
    monkeypatch.setattr(GLib, "idle_add", idle_add_mock)

    loader._query_packagekit()

    dbus.SessionBus.assert_called_once_with(private=True)
    mock_bus.set_exit_on_disconnect.assert_called_once_with(False)
    idle_add_mock.assert_called_once_with(loader._on_packagekit_done, False, mock_bus)
    mock_bus.close.assert_called_once()
    loader._query_cups.assert_called_once()

def test_duplicate_mode_page_order():
    np = get_dummy_gui()
    np.dialog_mode = "duplicate"
    order = np._getPagesOrderForDialogMode()
    assert order == [
        np.PAGE_DESCRIBE_PRINTER,
        np.PAGE_INSTALLABLE_OPTIONS,
    ]


def test_make_name_unique_uses_incrementing_collision_suffixes():
    np = get_dummy_gui()
    np.printers = {}
    assert np.makeNameUnique("printer") == "printer"

    existing = type("ExistingPrinter", (), {
        "discovered": False,
        "name": "printer",
    })()
    np.printers = {"printer": existing}
    assert np.makeNameUnique("printer") == "printer-2"

    np.printers["printer-1"] = type("ExistingPrinter", (), {
        "discovered": False,
        "name": "printer-1",
    })()
    assert np.makeNameUnique("printer") == "printer-2"

    np.printers["printer-2"] = type("ExistingPrinter", (), {
        "discovered": False,
        "name": "printer-2",
    })()
    assert np.makeNameUnique("printer") == "printer-3"


@pytest.mark.parametrize("source_name,existing_names,expected_name", [
    ("Printer", ["Printer"], "Printer-1"),
    ("Printer", ["Printer", "Printer-1", "Printer-2"], "Printer-3"),
    ("Printer-2", ["Printer-2"], "Printer-3"),
    ("Printer-2", ["Printer-2", "Printer-3"], "Printer-4"),
    ("Printer2", ["Printer2"], "Printer2-1"),
    ("Printer123", ["Printer123"], "Printer123-1"),
    ("Printer-2024-A", ["Printer-2024-A"], "Printer-2024-A-1"),
    ("Boomaga", ["Boomaga"], "Boomaga-1"),
    ("Boomaga", ["Boomaga", "Boomaga-1"], "Boomaga-2"),
    ("Boomaga", ["Boomaga", "Boomaga-1", "Boomaga-2"], "Boomaga-3"),
    ("Boomaga-2", ["Boomaga-2"], "Boomaga-3"),
    ("Boomaga-2", ["Boomaga-2", "Boomaga-3"], "Boomaga-4"),
    ("Xerox-Xerox(R)-B235-MFP", ["Xerox-Xerox(R)-B235-MFP"],
     "Xerox-Xerox(R)-B235-MFP-1"),
])
def test_duplicate_name_uses_existing_queue_name(source_name, existing_names,
                                                 expected_name):
    np = get_dummy_gui()
    np.printers = {
        name: MockExistingPrinter(name)
        for name in existing_names
    }

    assert np._makeDuplicateNameUnique(source_name) == expected_name


def test_duplicate_initialisation_preserves_metadata_and_original_ppd(monkeypatch):
    monkeypatch.setattr(cups, "PPD", MockCupsPPD)
    np = get_dummy_gui()
    np._name = "Office Printer"
    np._device_uri = "ipp://printer.example/ipp/print"
    np._description = "Original description"
    np._location = "Reception"
    np._is_shared = True
    np.orig_ppd = MockCupsPPD({"NickName": "Xerox B235 MFP"})
    np._makeDuplicateNameUnique = MagicMock(return_value="Office-Printer")
    np.entNPName = MagicMock()
    np.entNPLocation = MagicMock()
    np.entNPDescription = MagicMock()
    np.entNPDriver = MagicMock()
    np.entSMBURI = MagicMock()
    np.entSMBUsername = MagicMock()
    np.entSMBPassword = MagicMock()
    np.isSharedCbx = MagicMock()
    np.rbtnChangePPDKeepSettings = MagicMock()
    np.NewPrinterWindow = MagicMock()
    np.ntbkNewPrinter = MagicMock()

    np._initialiseDuplicateMode()

    assert np.ppd is np.orig_ppd
    assert np.device.id == ""
    assert np.device.make_and_model == ""
    np.entNPName.set_text.assert_called_with("Office-Printer")
    np.entNPDescription.set_text.assert_called_with("Original description")
    np.entNPLocation.set_text.assert_called_with("Reception")
    np.isSharedCbx.set_active.assert_called_with(True)
    np.entNPDriver.set_text.assert_called_with("Xerox B235 MFP")
    np._makeDuplicateNameUnique.assert_called_with("Office Printer")
    np.ntbkNewPrinter.set_current_page.assert_called_with(
        np.PAGE_DESCRIBE_PRINTER)


def test_duplicate_initialisation_reuses_discovered_device_identity(monkeypatch):
    monkeypatch.setattr(cups, "PPD", MockCupsPPD)
    np = get_dummy_gui()
    np._name = "Office Printer"
    np._device_uri = "ipps://Xerox%20B235._ipps._tcp.local"
    np._description = "Original description"
    np._location = "Reception"
    np._is_shared = True
    np.orig_ppd = MockCupsPPD({"NickName": "Xerox B235 MFP"})
    np.discovered_device = cupshelpers.Device(
        np._device_uri,
        **{"device-id": "MFG:Xerox;MDL:Xerox(R) B235 MFP;"
           "CMD:PCLM,PS,PWGRaster;",
              "device-info": "Xerox printer (driverless)",
           "device-make-and-model": "Xerox Xerox(R) B235 MFP"})
    np._makeDuplicateNameUnique = MagicMock(return_value="Office-Printer")
    np.entNPName = MagicMock()
    np.entNPLocation = MagicMock()
    np.entNPDescription = MagicMock()
    np.entNPDriver = MagicMock()
    np.entSMBURI = MagicMock()
    np.entSMBUsername = MagicMock()
    np.entSMBPassword = MagicMock()
    np.isSharedCbx = MagicMock()
    np.rbtnChangePPDKeepSettings = MagicMock()
    np.NewPrinterWindow = MagicMock()
    np.ntbkNewPrinter = MagicMock()

    np._initialiseDuplicateMode()

    assert np.device is np.discovered_device
    assert np.device.driverless is True
    assert np.device.id_dict["MFG"] == "Xerox"
    assert np.device.id_dict["MDL"] == "Xerox(R) B235 MFP"
    assert np.device.id_dict["CMD"] == ["PCLM", "PS", "PWGRaster"]
    np._makeDuplicateNameUnique.assert_called_with("Office Printer")


def test_duplicate_uses_queue_name_for_suffixed_source(monkeypatch):
    monkeypatch.setattr(cups, "PPD", MockCupsPPD)
    np = get_dummy_gui()
    np._name = "Xerox-Xerox(R)-B235-MFP-2"
    np._device_uri = "ipps://Xerox%20B235._ipps._tcp.local"
    np._description = "Original description"
    np._location = "Reception"
    np._is_shared = True
    np.orig_ppd = MockCupsPPD({"NickName": "Xerox B235 MFP"})
    np.discovered_device = cupshelpers.Device(
        np._device_uri,
        **{"device-id": "MFG:Xerox;MDL:Xerox(R) B235 MFP;",
           "device-make-and-model": "Xerox Xerox(R) B235 MFP"})
    np._makeDuplicateNameUnique = MagicMock(
        return_value="Xerox-Xerox(R)-B235-MFP-4")
    np.entNPName = MagicMock()
    np.entNPLocation = MagicMock()
    np.entNPDescription = MagicMock()
    np.entNPDriver = MagicMock()
    np.entSMBURI = MagicMock()
    np.entSMBUsername = MagicMock()
    np.entSMBPassword = MagicMock()
    np.isSharedCbx = MagicMock()
    np.rbtnChangePPDKeepSettings = MagicMock()
    np.NewPrinterWindow = MagicMock()
    np.ntbkNewPrinter = MagicMock()

    np._initialiseDuplicateMode()

    np._makeDuplicateNameUnique.assert_called_with("Xerox-Xerox(R)-B235-MFP-2")
    np.entNPName.set_text.assert_called_with(
        "Xerox-Xerox(R)-B235-MFP-4")


def test_duplicate_initialisation_falls_back_without_fake_device_identity(monkeypatch):
    monkeypatch.setattr(cups, "PPD", MockCupsPPD)
    np = get_dummy_gui()
    np._name = "Unavailable Printer"
    np._device_uri = "ipps://unavailable.example/ipp/print"
    np._description = "Original description"
    np._location = "Reception"
    np._is_shared = False
    np.orig_ppd = MockCupsPPD({"NickName": "Original Driver"})
    np.device_id = ""
    np.device_make_and_model = ""
    np._makeDuplicateNameUnique = MagicMock(return_value="Unavailable-Printer")
    np.entNPName = MagicMock()
    np.entNPLocation = MagicMock()
    np.entNPDescription = MagicMock()
    np.entNPDriver = MagicMock()
    np.entSMBURI = MagicMock()
    np.entSMBUsername = MagicMock()
    np.entSMBPassword = MagicMock()
    np.isSharedCbx = MagicMock()
    np.rbtnChangePPDKeepSettings = MagicMock()
    np.NewPrinterWindow = MagicMock()
    np.ntbkNewPrinter = MagicMock()

    np._initialiseDuplicateMode()

    assert np.ppd is np.orig_ppd
    assert np.device.id == ""
    assert np.device.make_and_model == ""
    assert np.device.id_dict["MFG"] == ""
    assert np.device.id_dict["MDL"] == ""
def test_duplicate_forward_uses_original_ppd_without_loading_or_matching():
    np = get_dummy_gui()
    np.dialog_mode = "duplicate"
    np.duplicate_driver_selection = False
    np.orig_ppd = MockCupsPPD({"NickName": "Xerox B235 MFP"})
    np.ppd = np.orig_ppd
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = np.PAGE_DESCRIBE_PRINTER
    np.btnNPForward = MagicMock()
    np.btnNPApply = MagicMock()
    np.btnNPBack = MagicMock()
    np.entNPName = MagicMock()
    np.entNPDriver = MagicMock()
    np.entNPName.get_text.return_value = "Xerox"
    np.printers = {}
    np.installable_options = False
    np.fillNPInstallableOptions = MagicMock(
        side_effect=lambda: setattr(np, "installable_options", True))
    np._handlePrinterInstallationMode = MagicMock()
    np.getNPPPD = MagicMock()
    np.setNPButtons = MagicMock()

    newprinter.NewPrinterGUI.nextNPTab(np)

    np._handlePrinterInstallationMode.assert_not_called()
    np.getNPPPD.assert_not_called()
    np._loadPPDsForDevice.assert_not_called()
    np.ntbkNewPrinter.set_current_page.assert_called_with(
        np.PAGE_INSTALLABLE_OPTIONS)
    assert np.ppd is np.orig_ppd


def test_duplicate_state_two_uses_existing_ppd_loader():
    np = get_dummy_gui()
    np.dialog_mode = "duplicate"
    np.duplicate_driver_selection = True
    np.ppds = None
    np._selectDeviceForInstallation = MagicMock()
    np._installHPScannerFilesIfNeeded = MagicMock()
    np._loadPPDsForDevice = MagicMock()

    result = newprinter.NewPrinterGUI._handlePrinterInstallationStage(
        np, newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD, 0)

    np._loadPPDsForDevice.assert_called_once()
    assert result == newprinter.NewPrinterGUI.INSTALL_RESULT_OPS_PENDING

def test_regression_getServerPPD_cancellation_real_v2_race(monkeypatch):
    """
    Test the V2 worker + nested GLib + on_NPCancel() production path.
    Verifies that real cancellation respects the worker thread lifecycle
    and does not trigger AttributeError when the late worker completes.
    """
    import authconn
    import threading
    from gi.repository import GLib

    np = get_dummy_gui()
    np.device = cupshelpers.Device(
        "ipp://test",
        **{
            "device-info": "driverless",
            "device-id": "MFG:Test;MDL:Printer;",
            "device-make-and-model": "Test Printer",
        }
    )
    np.device.driverless = True

    np.NewPrinterWindow = MagicMock()
    np.emit = MagicMock()

    np.cups = authconn.Connection(host='127.0.0.1', port=631, encryption=cups.HTTP_ENCRYPT_NEVER)
    np.cups._begin_operation = MagicMock()
    np.cups._end_operation = MagicMock()

    worker_blocked = threading.Event()
    cancel_completed = threading.Event()

    main_thread_id = threading.get_ident()
    worker_thread_id = [None]

    class SlowSpyConnection:
        def __init__(self, *args, **kwargs):
            pass

        def getServerPPD(self, ppdname):
            worker_thread_id[0] = threading.get_ident()
            worker_blocked.set()

            if not cancel_completed.wait(timeout=5.0):
                raise RuntimeError("Test timeout: GLib callback did not complete cancellation")

            return "/tmp/fake_ppd"

        def setClientName(self, name):
            pass

    monkeypatch.setattr(cups, "Connection", SlowSpyConnection)
    monkeypatch.setattr(cups, "PPD", MagicMock())

    def fire_cancel():
        if not worker_blocked.is_set():
            return True

        real_cancel = newprinter.NewPrinterGUI.on_NPCancel.__get__(np)
        real_cancel(None)

        cancel_completed.set()
        return False

    GLib.idle_add(fire_cancel)

    np._validateDriverlessPPD = newprinter.NewPrinterGUI._validateDriverlessPPD.__get__(np)
    real_install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)

    real_install(None, 0, 1)

    assert worker_thread_id[0] is not None, "Worker never executed"
    assert worker_thread_id[0] != main_thread_id, "Worker executed on the main thread"
    assert np.device is None, "on_NPCancel failed to clear device state"
def test_regression_worker_timeout_races(monkeypatch):
    import authconn
    import threading
    import time
    from gi.repository import GLib

    np = get_dummy_gui()
    np.device = cupshelpers.Device(
        "ipp://test",
        **{
            "device-info": "driverless",
            "device-id": "MFG:Test;MDL:Printer;",
            "device-make-and-model": "Test Printer",
        }
    )
    np.device.driverless = True

    np.NewPrinterWindow = MagicMock()
    np.emit = MagicMock()

    np.cups = authconn.Connection(host='127.0.0.1', port=631, encryption=cups.HTTP_ENCRYPT_NEVER)
    np.cups._begin_operation = MagicMock()
    np.cups._end_operation = MagicMock()
    np.cups._cancel = False

    worker_block_event = threading.Event()
    worker_can_finish = threading.Event()
    conn_created = [0]

    class MasterSpyConnection:
        def __init__(self, *args, **kwargs):
            conn_created[0] += 1

        def getServerPPD(self, ppdname):
            if ppdname == "driverless:timeout":
                worker_block_event.set()
                worker_can_finish.wait()
                return "/tmp/fake_ppd"
            elif ppdname == "driverless:valueerror":
                raise ValueError("Intentional worker exception")
            elif ppdname == "driverless:authfail":
                raise cups.IPPError(cups.IPP_NOT_AUTHORIZED, 'auth')
            elif ppdname == "driverless:cancel":
                worker_block_event.set()
                worker_can_finish.wait()
                return "/tmp/fake_ppd"
            elif ppdname == "driverless:race":
                worker_block_event.set()
                worker_can_finish.wait()
                return "/tmp/fake_ppd"
            else:
                return "/tmp/fake_ppd"

        def setClientName(self, name):
            pass

    monkeypatch.setattr(cups, "Connection", MasterSpyConnection)
    monkeypatch.setattr(cups, "PPD", MagicMock())
    np._validateDriverlessPPD = newprinter.NewPrinterGUI._validateDriverlessPPD.__get__(np)

    original_execute = np.cups._execute_in_worker
    def execute_with_timeout(fname, *args, **kwds):
        kwds.setdefault('_timeout', 0.1)
        return original_execute(fname, *args, **kwds)
    np.cups._execute_in_worker = execute_with_timeout

    # Initialize worker by doing a normal request first
    res = np.cups._execute_in_worker('getServerPPD', 'driverless:normal', _timeout=2.0)
    assert res == "/tmp/fake_ppd"

    worker_finished = threading.Event()
    original_task_done = np.cups._worker_queue.task_done

    def mock_task_done():
        original_task_done()
        worker_finished.set()

    # Wrap the test body in try/finally to ensure background threads don't hang the suite on failure
    try:
        np.cups._worker_queue.task_done = mock_task_done



        # 2. Blocked worker & Fail-fast
        worker_block_event.clear()
        worker_can_finish.clear()
        worker_finished.clear()
        try:
            np.cups._execute_in_worker('getServerPPD', 'driverless:timeout', _timeout=0.1)
            assert False, "Should have timed out"
        except authconn.WorkerTimeoutError:
            pass

        assert worker_block_event.is_set(), "Worker should be blocked"

        try:
            np.cups._execute_in_worker('getServerPPD', 'driverless:normal')
            assert False, "Should have raised WorkerUnavailableError immediately"
        except authconn.WorkerUnavailableError as e:
            assert "unavailable or busy" in str(e)

        # Wait for IDLE deterministically
        worker_can_finish.set() # Let it recover
        worker_finished.wait(2.0)

        with np.cups._worker_lock:
            assert np.cups._worker_state == 'IDLE', "Did not recover to IDLE"

        # 3. Late result isolation (Worker finishes after timeout has already triggered)
        worker_block_event.clear()
        worker_can_finish.clear()
        worker_finished.clear()

        try:
            np.cups._execute_in_worker('getServerPPD', 'driverless:timeout', _timeout=0.1)
            assert False, "Should have timed out"
        except authconn.WorkerTimeoutError:
            pass

        # Main thread has exited timeout loop. Unblock worker.
        worker_can_finish.set()
        worker_finished.wait(2.0)

        assert np.cups._worker_state == 'IDLE', "Worker must be IDLE after late completion"

        # 4. Recovery safe
        conn_count_before = conn_created[0]
        res = np.cups._execute_in_worker('getServerPPD', 'driverless:normal', _timeout=2.0)
        assert res == "/tmp/fake_ppd"
        assert conn_created[0] > conn_count_before, "Connection must have been recreated"

        # 5. Auth retry behavior through _authloop()
        auth_called = [False]
        orig_perform_auth = np.cups._perform_authentication
        def mock_perform_auth(*args, **kwds):
            auth_called[0] = True
            np.cups._cancel = True
            np.cups._cannot_auth = False
            return -1 # Cancel further retry

        try:
            np.cups._perform_authentication = mock_perform_auth
            try:
                np.cups.run_on_worker(np.cups.getServerPPD)('driverless:authfail')
            except cups.IPPError:
                pass
        finally:
            np.cups._perform_authentication = orig_perform_auth
        assert auth_called[0], "Authloop should have triggered _perform_authentication"

        # 6. Cancellation during GLib loop
        worker_block_event.clear()
        worker_can_finish.clear()
        def fire_cancel():
            if worker_block_event.wait(0.5):
                np.on_NPCancel(None)
                worker_can_finish.set()
            return False
        GLib.idle_add(fire_cancel)

        res = np._validateDriverlessPPD('driverless:cancel')
        assert res is None, "Should discard late result due to cancellation"
        assert np.device is None
        assert np.cups._worker_state == 'IDLE'

        # 7. Unavoidable Race Window (Worker finishes while main thread is evaluating timeout)
        worker_block_event.clear()
        worker_can_finish.clear()
        worker_finished.clear()

        original_monotonic = time.monotonic
        mock_calls = [0]
        def mock_monotonic():
            mock_calls[0] += 1
            if mock_calls[0] > 1 and worker_block_event.is_set() and not worker_can_finish.is_set():
                # We have entered the poll() evaluation and the worker is blocked on the CUPS call.
                # Unblock the worker and wait for it to finish publishing the result.
                worker_can_finish.set()
                worker_finished.wait(2.0)
                # Advance the clock to guarantee the timeout condition evaluates to True.
                return original_monotonic() + 100.0
            return original_monotonic()

        monkeypatch.setattr(authconn.time, "monotonic", mock_monotonic)

        res_race = np.cups._execute_in_worker('getServerPPD', 'driverless:race', _timeout=0.1)
        assert res_race == "/tmp/fake_ppd", "Must succeed because worker finished during the poll evaluation"
        assert np.cups._worker_state == 'IDLE'

        # 8. Transient BUSY state
        res1 = np.cups._execute_in_worker('getServerPPD', 'driverless:normal', _timeout=2.0)
        assert res1 == "/tmp/fake_ppd"
        res2 = np.cups._execute_in_worker('getServerPPD', 'driverless:normal', _timeout=2.0)
        assert res2 == "/tmp/fake_ppd"

        # 9. Exception propagation
        try:
            np.cups._execute_in_worker('getServerPPD', 'driverless:valueerror', _timeout=2.0)
            assert False, "Should have raised ValueError"
        except ValueError as e:
            assert "Intentional worker exception" in str(e)

        assert np.cups._worker_state == 'IDLE', "Worker must be IDLE after exception"

        res_after_err = np.cups._execute_in_worker('getServerPPD', 'driverless:normal', _timeout=2.0)
        assert res_after_err == "/tmp/fake_ppd"

    finally:
        worker_can_finish.set()
        worker_block_event.set()
        worker_finished.set()
        np.cups._worker_queue.task_done = original_task_done


def test_generic_worker_wrapper_api(monkeypatch):
    """Verify run_on_worker executes off the main thread, pumps GLib events, supports both
    string method names and worker-bound callables, and executes sequentially without leaks."""
    c = authconn.Connection(host='127.0.0.1', port=631, encryption=cups.HTTP_ENCRYPT_NEVER)
    main_thread = threading.current_thread()
    worker_threads = []
    glib_pumped = []

    class SpyConn:
        def __init__(self, *args, **kwargs):
            pass

        def getPPD(self, name):
            worker_threads.append(threading.current_thread())
            time.sleep(0.04)
            if name == "broken":
                raise cups.IPPError(cups.IPP_INTERNAL_ERROR, "failed")
            return f"/tmp/ppd_{name}"

    monkeypatch.setattr(authconn.cups, "Connection", SpyConn)

    # Schedule a GLib idle callback with standard priority to verify main loop pumps during worker wait
    def on_idle():
        glib_pumped.append(True)
        return False

    GLib.idle_add(on_idle, priority=GLib.PRIORITY_DEFAULT)

    # 1. String method name wrapper
    res = c.run_on_worker('getPPD')("myprinter")
    assert res == "/tmp/ppd_myprinter"
    assert len(worker_threads) == 1
    assert worker_threads[0] != main_thread
    assert len(glib_pumped) > 0, "GLib main loop must pump events while worker is executing"

    # 2. Worker-bound callable wrapper
    def custom_worker_op(conn, x, y):
        worker_threads.append(threading.current_thread())
        assert isinstance(conn, SpyConn)
        return x + y
    custom_worker_op._with_connection = True

    res2 = c.run_on_worker(custom_worker_op)(10, 20)
    assert res2 == 30
    assert len(worker_threads) == 2
    assert worker_threads[1] != main_thread

    # 3. Sequential execution immediately after previous completion
    res3 = c.run_on_worker('getPPD')("secondprinter")
    assert res3 == "/tmp/ppd_secondprinter"
    assert c._worker_state == 'IDLE'

    # 4. Exception propagation out of wrapper
    try:
        c.run_on_worker('getPPD')("broken")
        assert False, "Should have raised IPPError"
    except cups.IPPError as e:
        assert e.args[0] == cups.IPP_INTERNAL_ERROR

    assert c._worker_state == 'IDLE', "Worker must be IDLE after exception"


def test_authloop_getPPD_offloading_and_retry(monkeypatch):
    """Verify getPPD offloads through _authloop and handles authentication challenge and retry."""
    c = authconn.Connection(host='127.0.0.1', port=631, encryption=cups.HTTP_ENCRYPT_NEVER)
    c._prompt_allowed = True
    c._cancel = False

    auth_calls = [0]
    ppd_calls = []

    class SpyConn:
        def __init__(self, *args, **kwargs):
            pass

        def getPPD(self, name):
            ppd_calls.append(len(ppd_calls))
            if len(ppd_calls) == 1:
                raise cups.IPPError(cups.IPP_NOT_AUTHORIZED, "unauthorized")
            return f"/tmp/ppd_{name}"

    monkeypatch.setattr(authconn.cups, "Connection", SpyConn)

    def mock_perform_authentication():
        auth_calls[0] += 1
        c._has_failed = False
        return 1 if len(ppd_calls) < 2 else 0

    monkeypatch.setattr(c, "_perform_authentication", mock_perform_authentication)

    res = c.run_on_worker(c.getPPD)("secure_printer")
    assert res == "/tmp/ppd_secure_printer"
    assert auth_calls[0] >= 2, "Authentication callback must be invoked on challenge"
    assert len(ppd_calls) == 2, "Worker must retry operation after authentication"
    assert c._worker_state == 'IDLE'


def test_ppdsloader_background_worker_responsiveness():
    """Verify PPDsLoader processes CPU-bound PPD indexing in background thread without freezing GTK."""
    import ppdsloader
    loader = ppdsloader.PPDsLoader(device_id="MFG:Test;MDL:Printer;", device_uri="ipp://test/printer")
    mock_conn = MagicMock()

    cups_result = {
        "foomatic:HP-LaserJet.ppd": {
            "ppd-make-and-model": ["HP LaserJet"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["HP"],
        },
        "driverless:ipps://TestPrinter._ipps._tcp.local/": {
            "ppd-make-and-model": ["Test Printer, driverless"],
            "ppd-natural-language": ["en"],
            "ppd-make": ["Test"],
            "ppd-device-id": ["MFG:Test;MDL:Printer;"],
        }
    }

    finished_fired = []
    glib_pumped_while_loading = []
    loop = GLib.MainLoop()

    def on_idle():
        glib_pumped_while_loading.append(True)
        return False

    GLib.idle_add(on_idle, priority=GLib.PRIORITY_DEFAULT)

    def on_finished(p):
        finished_fired.append(True)
        loop.quit()

    loader.connect("finished", on_finished)

    # Start processing via _cups_reply
    loader._cups_reply(mock_conn, cups_result)
    assert loader._processing_thread is not None, "Processing thread must be spawned"
    assert loader._processing_thread != threading.current_thread(), "PPD processing must run outside GTK main thread"

    # Run loop until finished signal fires from background worker completion
    loop.run()

    assert len(finished_fired) == 1
    assert len(glib_pumped_while_loading) > 0, "GTK main loop must pump events while PPDs are parsed"
    ppds_obj = loader.get_ppds()
    assert "foomatic:HP-LaserJet.ppd" in ppds_obj.ppds
    assert hasattr(ppds_obj, "makes") and bool(ppds_obj.makes), "Makes index must be pre-indexed on worker thread"
    assert "driverless:ipps://TestPrinter._ipps._tcp.local/" in loader.get_driverless_ppds()
    assert loader.get_ppdsmatch_result() is not None


def test_ppdsloader_destroy_cancels_emission():
    """Verify calling destroy() on PPDsLoader prevents finished signal emission."""
    import ppdsloader
    loader = ppdsloader.PPDsLoader(device_id="MFG:Test;MDL:Printer;", device_uri="ipp://test/printer")
    mock_conn = MagicMock()

    finished_fired = []
    loader.connect("finished", lambda p: finished_fired.append(True))

    loader.destroy()
    loader._cups_reply(mock_conn, {})

    if getattr(loader, '_processing_thread', None) is not None:
        loader._processing_thread.join()

    # Flush main loop
    ctx = GLib.MainContext.default()
    while ctx.pending():
        ctx.iteration(False)

    assert len(finished_fired) == 0, "Finished signal must not be emitted when destroyed"


def test_choose_driver_responsiveness_and_spinner_lifecycle():
    """Verify on_btnNPChooseDriver_clicked sets loading spinner, resets driverless flag,
    and advances tab responsively."""
    np = newprinter.NewPrinterGUI.__new__(newprinter.NewPrinterGUI)
    np.dialog_mode = 'printer'
    np.device = MagicMock()
    np.device.driverless = True
    np.exactdrivermatch = True
    np.searchedfordriverpackages = False
    spinner_states = []
    np._set_driver_ppd_loading = lambda state: spinner_states.append(state)
    np.rbtnNPFoomatic = MagicMock()
    np.on_rbtnNPFoomatic_toggled = MagicMock()
    np.ntbkNewPrinter = MagicMock()
    np.PAGE_SELECT_INSTALL_METHOD = 1
    next_tab_calls = []
    np.nextNPTab = lambda step=None: next_tab_calls.append(step)
    np.ppds = None
    np.ppdsloader = None

    np.on_btnNPChooseDriver_clicked(MagicMock())

    assert spinner_states[0] is True, "Driver loading spinner must be started immediately"
    assert np.device.driverless is False
    assert np.exactdrivermatch is False
    assert np.searchedfordriverpackages is True
    assert next_tab_calls == [0]


def test_duplicate_device_lookup_preserves_policykit_and_keeps_gtk_responsive(monkeypatch):
    """Verify _get_discovered_device_for_uri uses asyncconn (PolicyKit) when cups is authconn.Connection,
    pumps the GLib main loop while pending, limits schemes, cleans up connection, and spawns no threads."""
    import importlib
    import authconn
    import asyncconn
    scp_module = importlib.import_module("system-config-printer")

    class DummySCP:
        _get_discovered_device_for_uri = scp_module.GUI._get_discovered_device_for_uri

    gui = DummySCP()
    gui.PrintersWindow = MagicMock()
    gui.connect_server = "local"
    gui.connect_encrypt = 0
    # Simulate production authconn
    gui.cups = authconn.Connection.__new__(authconn.Connection)

    events_pumped = []
    conn_instances = []
    get_devices_calls = []

    class FakeAsyncConn:
        def __init__(self, parent=None, host=None, encryption=None):
            self.parent = parent
            self.host = host
            self.encryption = encryption
            self.destroyed = False
            conn_instances.append(self)

        def destroy(self):
            self.destroyed = True

    def fake_get_devices(conn, **kwds):
        get_devices_calls.append((conn, kwds))
        reply_handler = kwds.get("reply_handler")

        def deliver_reply():
            dev_dict = {
                "device-id": "MFG:Xerox;MDL:B235;",
                "device-info": "Xerox B235 (driverless)",
                "device-make-and-model": "Xerox B235",
            }
            fake_device = cupshelpers.Device("ipps://Xerox%20B235._ipps._tcp.local", **dev_dict)
            reply_handler(conn, {fake_device.uri: fake_device})
            return False

        def on_idle():
            events_pumped.append("idle_ran")
            GLib.idle_add(deliver_reply)
            return False

        GLib.idle_add(on_idle)

    monkeypatch.setattr(asyncconn, "Connection", FakeAsyncConn)
    monkeypatch.setattr(cupshelpers, "getDevices", fake_get_devices)

    thread_count_before = threading.active_count()
    device = gui._get_discovered_device_for_uri("ipps://Xerox%20B235._ipps._tcp.local")
    thread_count_after = threading.active_count()

    assert thread_count_after == thread_count_before, "No extra threads must be created"
    assert len(events_pumped) > 0, "GLib main loop must actively pump events while device lookup is pending"
    assert device is not None
    assert device.uri == "ipps://Xerox%20B235._ipps._tcp.local"
    assert device.id_dict["MFG"] == "Xerox"
    assert len(conn_instances) == 1
    assert conn_instances[0].parent is gui.PrintersWindow
    assert conn_instances[0].host == "local"
    assert conn_instances[0].destroyed is True, "Connection must be destroyed after lookup"

    conn_arg, kwds_arg = get_devices_calls[0]
    assert "include_schemes" in kwds_arg
    assert "ipps" in kwds_arg["include_schemes"]
    assert "dnssd" in kwds_arg["include_schemes"]


def test_duplicate_device_lookup_error_and_timeout_resilience(monkeypatch):
    """Verify _get_discovered_device_for_uri exits cleanly on timeout or D-Bus error without freezing or raising."""
    import importlib
    import authconn
    import asyncconn
    scp_module = importlib.import_module("system-config-printer")

    class DummySCP:
        _get_discovered_device_for_uri = scp_module.GUI._get_discovered_device_for_uri

    gui = DummySCP()
    gui.PrintersWindow = MagicMock()
    gui.connect_server = None
    gui.connect_encrypt = None
    gui.cups = authconn.Connection.__new__(authconn.Connection)

    # 1. Error callback path
    class ErrorAsyncConn:
        def __init__(self, *a, **k):
            self.destroyed = False

        def destroy(self):
            self.destroyed = True

    def error_get_devices(conn, **kwds):
        err_handler = kwds.get("error_handler")
        GLib.idle_add(lambda: err_handler(conn, RuntimeError("PolicyKit error")) and False)

    monkeypatch.setattr(asyncconn, "Connection", ErrorAsyncConn)
    monkeypatch.setattr(cupshelpers, "getDevices", error_get_devices)

    res_err = gui._get_discovered_device_for_uri("ipp://test/printer")
    assert res_err is None, "Must return None on discovery error"

    # 2. Timeout path & late reply isolation
    captured_reply_handler = [None]
    class TimeoutAsyncConn:
        def __init__(self, *a, **k):
            self.destroyed = False

        def destroy(self):
            self.destroyed = True

    def timeout_get_devices(conn, **kwds):
        captured_reply_handler[0] = kwds.get("reply_handler")

    monkeypatch.setattr(asyncconn, "Connection", TimeoutAsyncConn)
    monkeypatch.setattr(cupshelpers, "getDevices", timeout_get_devices)
    orig_timeout_add = GLib.timeout_add
    def fast_timeout_add(interval, callback):
        return orig_timeout_add(10, callback)
    monkeypatch.setattr(GLib, "timeout_add", fast_timeout_add)

    res_timeout = gui._get_discovered_device_for_uri("ipp://test/printer")
    assert res_timeout is None, "Must return None on discovery timeout"

    # 3. Late reply after timeout does not raise or corrupt state
    if captured_reply_handler[0]:
        fake_dev = cupshelpers.Device("ipp://test/printer")
        # Invoking late reply handler on destroyed/abandoned connection must be safe
        captured_reply_handler[0](TimeoutAsyncConn(), {fake_dev.uri: fake_dev})


def test_duplicate_printer_loading_ui_responsiveness(monkeypatch):
    import importlib
    import gi
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk, GLib

    scp_module = importlib.import_module("system-config-printer")

    gui = scp_module.GUI.__new__(scp_module.GUI)
    gui.PrintersWindow = Gtk.Window()
    gui.dests_iconview = MagicMock()
    gui.printers = {}
    gui._duplicating = False
    gui.desensitise_new_printer_widgets = MagicMock()
    gui.sensitise_new_printer_widgets = MagicMock()
    gui.monitor = MagicMock()
    gui.newPrinterGUI = MagicMock()
    gui.connect_server = None
    gui.connect_encrypt = None

    gui.cups = MagicMock()

    # Set up selected item
    gui.dests_iconview.get_selected_items.return_value = ["path"]
    model_mock = MagicMock()
    model_mock.get_value.return_value = "TestPrinter"
    gui.dests_iconview.get_model.return_value = model_mock

    printer_mock = MagicMock()
    printer_mock.is_class = False
    printer_mock.device_uri = "test://uri"
    gui.printers["TestPrinter"] = printer_mock

    # We will track dialog visibility by patching Gtk.Dialog.show_all and destroy
    dialog_state = {"visible": False, "created": False}
    original_show_all = Gtk.Dialog.show_all
    original_destroy = Gtk.Dialog.destroy

    def mock_show_all(self):
        dialog_state["visible"] = True
        dialog_state["created"] = True
        original_show_all(self)

    def mock_destroy(self):
        dialog_state["visible"] = False
        original_destroy(self)

    monkeypatch.setattr(Gtk.Dialog, "show_all", mock_show_all)
    monkeypatch.setattr(Gtk.Dialog, "destroy", mock_destroy)

    events_pumped = []

    def fake_getPPD(name):
        assert dialog_state["visible"], "Loading dialog must be visible during retrieval"

        # simulate user repeatedly clicking duplicate
        gui.on_duplicate_activate()
        assert gui.cups.getPPD.call_count == 1, "Repeated click should not launch concurrent operation"

        def on_idle():
            events_pumped.append("idle_ran")
            loop.quit()
            return False

        loop = GLib.MainLoop()
        GLib.idle_add(on_idle)
        loop.run()

        return "fake_ppd.ppd"

    gui.cups.getPPD = MagicMock(side_effect=fake_getPPD)

    gui._get_discovered_device_for_uri = MagicMock(return_value=None)

    gui.on_duplicate_activate()

    assert "idle_ran" in events_pumped, "GLib events were not processed"
    assert not dialog_state["visible"], "Dialog was not cleaned up on success"
    assert not gui._duplicating, "Duplicating flag was not reset on success"

    # Now test error path
    gui.cups.getPPD = MagicMock(side_effect=RuntimeError("timeout"))
    dialog_state["visible"] = False
    dialog_state["created"] = False
    gui.on_duplicate_activate()

    assert not dialog_state["visible"], "Dialog was not cleaned up on error"
    assert not gui._duplicating, "Duplicating flag was not reset on error"
def test_duplicate_choose_different_driver_preserves_uri():
    """Verify that in duplicate mode, getDeviceURI returns the original device URI, and does not parse unvisited UI widgets."""
    np = get_dummy_gui()
    np.getDeviceURI = newprinter.NewPrinterGUI.getDeviceURI.__get__(np)
    np.dialog_mode = "duplicate"
    np.duplicate_driver_selection = True

    np.device = MagicMock()
    np.device.uri = "socket://192.168.1.50"
    np.device.type = "socket"

    uri = np.getDeviceURI()
    assert uri == "socket://192.168.1.50", "getDeviceURI must preserve the device URI in duplicate driver selection."


def test_duplicate_driver_selection_fallback_to_orig_ppd():
    """Verify that if the device is not discovered on the network, duplicate mode falls back to matching the original PPD's Make/Model."""
    np = get_dummy_gui()
    np._installPrinterFromDeviceID = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    np.dialog_mode = "duplicate"
    np.duplicate_driver_selection = True

    np.device = MagicMock()
    np.device.id = ""
    np.device.make_and_model = ""
    np.device.driverless = False
    np.devid = ""
    np.device._driverless_failed = False

    np.orig_ppd = MockCupsPPD({"NickName": "Original Make Model Printer"})

    np.ppds = MagicMock()
    np.ppds.getInfoFromModel.return_value = {"original-driver": {"ppd-make-and-model": "Original Make Model Printer"}}

    np._installPrinterOrSearchForDriver = MagicMock(return_value=True)

    newprinter.nonfatalException = lambda *args: None

    np._installPrinterFromDeviceID("", 2, 1)

    np._installPrinterOrSearchForDriver.assert_called_with("", "original-driver", "exact", 2, 1)


def test_duplicate_printer_driverless_ppd_selection_fallback():
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    import gi
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk, GLib
    import newprinter
    import cupshelpers

    gui = newprinter.NewPrinterGUI()
    gui.printers = {}
    gui.cups = MagicMock()

    class FakePPD:
        def findAttr(self, name):
            class Attr:
                pass
            a = Attr()
            if name == "1284DeviceID":
                a.value = "MFG:Xerox;MDL:B235;"
                return a
            elif name == "ModelName":
                a.value = "Xerox B235"
                return a
            elif name == "NickName":
                a.value = "Xerox B235, driverless, cups-filters 1.28.15"
                return a
            return None

    orig_ppd = FakePPD()

    gui.init("duplicate", device_uri="socket://192.168.1.100", name="Xerox", ppd=orig_ppd, discovered_device=None)

    assert gui.device.id == "MFG:Xerox;MDL:B235;"
    assert gui.device.make_and_model == "Xerox B235"
    assert gui.device.driverless is True

    gui.on_btnNPChooseDriver_clicked(None)
    assert gui.device.driverless is True


def test_change_ppd_mode_reconstructs_device_from_orig_ppd():
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    import gi
    gi.require_version('Gtk', '3.0')
    import newprinter

    gui = newprinter.NewPrinterGUI()
    gui.printers = {}
    gui.cups = MagicMock()

    class FakePPD:
        def findAttr(self, name):
            class Attr:
                pass
            a = Attr()
            if name == "1284DeviceID":
                a.value = "MFG:Xerox;MDL:B235;"
                return a
            elif name == "ModelName":
                a.value = "Xerox B235 MFP"
                return a
            elif name == "NickName":
                a.value = "Xerox B235 MFP, driverless, cups-filters 1.28.15"
                return a
            return None

    orig_ppd = FakePPD()
    gui.init("ppd", device_uri="ipp://printer.local/ipp/print", name="Xerox_B235", ppd=orig_ppd, devid="")

    assert gui.device.id == "MFG:Xerox;MDL:B235;"
    assert gui.device.make_and_model == "Xerox B235 MFP"
    assert gui.device.driverless is True


def test_driverless_validation_does_not_pass_duplicate_spinner(monkeypatch):
    """Verify driverless PPD validation runs on worker without passing a duplicate spinner,
    preserving the 'Searching for drivers' UI spinner as the sole progress indicator."""
    np = get_dummy_gui()
    np.device = cupshelpers.Device(
        "ipp://test-printer.local",
        **{
            "device-info": "Xerox Test Printer",
            "device-id": "MFG:Xerox;MDL:B235;",
            "device-make-and-model": "Xerox B235",
        }
    )
    np.device.driverless = True
    np.spinner = MagicMock(name="bottom_left_spinner")
    np.cups = authconn.Connection(host='127.0.0.1', port=631, encryption=cups.HTTP_ENCRYPT_NEVER)
    np.cups._begin_operation = MagicMock()
    np.cups._end_operation = MagicMock()

    captured_worker_calls = []

    def spy_run_on_worker(op, **kwargs):
        captured_worker_calls.append({
            "op": op,
            "spinner": kwargs.get("spinner", None),
            "feedback": kwargs.get("feedback", None),
        })
        def fake_worker_call(ppdname):
            with tempfile.NamedTemporaryFile(delete=False, suffix=".ppd") as tmp:
                tmp.write(b"*PPD-Adobe: \"4.3\"\n")
                return tmp.name
        return fake_worker_call

    np.cups.run_on_worker = spy_run_on_worker
    monkeypatch.setattr(cups, "PPD", MagicMock())

    real_validate = newprinter.NewPrinterGUI._validateDriverlessPPD.__get__(np)
    result = real_validate("driverless:ipp://test-printer.local")

    assert len(captured_worker_calls) == 1, "Validation must run through run_on_worker"
    call_info = captured_worker_calls[0]
    assert call_info["op"] == np.cups.getServerPPD
    assert call_info["spinner"] is None, "Must NOT pass self.spinner to run_on_worker to prevent duplicate spinner"
    assert call_info["feedback"] is None, "Must NOT pass feedback to run_on_worker"
    assert np.spinner.show.call_count == 0, "Bottom-left spinner must not be shown"
    assert np.spinner.start.call_count == 0, "Bottom-left spinner must not be started"


def test_multiprotocol_device_grouped_in_ui_and_connection_selection():
    """Verify that when a physical printer is discovered via multiple protocols
    (e.g. IPPS and LPD), it appears only ONCE in the device list and that
    the Connections view allows switching between connection methods."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    from unittest.mock import MagicMock, patch
    import gi
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk
    import newprinter
    import cupshelpers

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    dev1 = cupshelpers.Device(
        'ipps://Broken%20Xerox%20B235%20MFP._ipps._tcp.local/',
        **{'device-class': 'network',
           'device-info': 'Broken Xerox B235 MFP',
           'device-make-and-model': 'Broken Xerox B235 MFP',
           'device-id': 'MFG:Broken Xerox;MDL:B235 MFP;CMD:PCLM,AppleRaster,URF,PWGRaster,PWG,JPEG,PS,TEXT;'})

    dev2 = cupshelpers.Device(
        'lpd://Broken%20Xerox%20B235%20MFP._printer._tcp.local/',
        **{'device-class': 'network',
           'device-info': 'Broken Xerox B235 MFP',
           'device-make-and-model': 'Xerox(R) B235 MFP',
           'device-id': 'MFG:Broken Xerox;MDL:B235 MFP;CMD:PS;'})

    devices_dict = {dev1.uri: dev1, dev2.uri: dev2}
    gui.add_devices(devices_dict, None, no_more=True)

    model = gui.tvNPDevices.get_model()
    matched_rows = []
    def scan(it):
        while it:
            pd = model.get_value(it, 1)
            if pd and pd.devices and any('Broken' in d.uri for d in pd.devices):
                matched_rows.append((model.get_path(it), pd))
            child = model.iter_children(it)
            if child:
                scan(child)
            it = model.iter_next(it)

    scan(model.get_iter_first())
    assert len(matched_rows) == 1, f"Expected 1 physical printer row, got {len(matched_rows)}"
    path, phys = matched_rows[0]
    assert len(phys.get_devices()) == 2

    row_label = model.get_value(model.get_iter(path), 0)
    assert row_label == 'Broken Xerox B235 MFP'
    assert '.local' not in row_label

    if path.get_depth() > 1:
        p = path.copy()
        p.up()
        gui.tvNPDevices.expand_row(p, False)

    gui.tvNPDevices.set_cursor(path)
    gui.on_tvNPDevices_cursor_changed(gui.tvNPDevices)

    uris_model = gui.tvNPDeviceURIs.get_model()
    assert len(uris_model) == 2, f"Expected 2 connections, got {len(uris_model)}"

    conn_labels = [uris_model[i][0] for i in range(len(uris_model))]
    assert 'LPD/LPR (queue "")' in conn_labels

    gui.tvNPDeviceURIs.set_cursor(Gtk.TreePath.new_from_indices([0]))
    gui.on_tvNPDeviceURIs_cursor_changed(gui.tvNPDeviceURIs)
    assert gui.device.uri == dev1.uri

    gui.tvNPDeviceURIs.set_cursor(Gtk.TreePath.new_from_indices([1]))
    gui.on_tvNPDeviceURIs_cursor_changed(gui.tvNPDeviceURIs)
    assert gui.device.uri == dev2.uri


def test_lpd_queue_formatting():
    """Verify LPD queue formatting in connections view:
    Empty queue should display as 'LPD/LPR (queue "")',
    and named queue should display as 'LPD/LPR (queue <name>)'."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    from unittest.mock import MagicMock, patch
    import newprinter
    import cupshelpers
    from PhysicalDevice import PhysicalDevice

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    dev_empty = cupshelpers.Device(
        'lpd://printer.example.com/',
        **{'device-class': 'network',
           'device-make-and-model': 'Test Printer',
           'device-id': 'MFG:Test;MDL:Printer;'})
    phys_empty = PhysicalDevice(dev_empty)
    model = gui.tvNPDevices.get_model()
    path = model.append(None, [phys_empty.get_info(), phys_empty, False])
    gui.tvNPDevices.set_cursor(model.get_path(path))
    gui.on_tvNPDevices_cursor_changed(gui.tvNPDevices)
    uris_model = gui.tvNPDeviceURIs.get_model()
    assert uris_model[0][0] == 'LPD/LPR (queue "")'

    dev_named = cupshelpers.Device(
        'lpd://printer.example.com/print',
        **{'device-class': 'network',
           'device-make-and-model': 'Test Printer 2',
           'device-id': 'MFG:Test;MDL:Printer 2;'})
    phys_named = PhysicalDevice(dev_named)
    path2 = model.append(None, [phys_named.get_info(), phys_named, False])
    gui.tvNPDevices.set_cursor(model.get_path(path2))
    gui.on_tvNPDevices_cursor_changed(gui.tvNPDevices)
    uris_model = gui.tvNPDeviceURIs.get_model()
    assert uris_model[0][0] == 'LPD/LPR (queue print)'


def test_switching_connection_does_not_reuse_stale_driverless_ppd():
    """Verify that when switching from an IPPS connection to an LPD connection
    on the same printer, the driverless IPP PPD is not reused for the LPD connection."""
    import cupshelpers
    import ppdsloader

    ipps_uri = "ipps://Xerox(R)%20B235%20MFP._ipps._tcp.local/"
    lpd_uri = "lpd://192.168.1.50/queue"
    ipps_ppd = f"driverless:{ipps_uri}"
    generic_ppd = "foomatic:Generic-PostScript.ppd"

    loader = ppdsloader.PPDsLoader()
    mock_conn = MagicMock()
    loader._cups_reply(mock_conn, {
        generic_ppd: {
            "ppd-make": ["Generic"],
            "ppd-make-and-model": ["Generic PostScript Printer"],
            "ppd-natural-language": ["en"],
            "ppd-device-id": ["MFG:Generic;MDL:PostScript;CMD:POSTSCRIPT;"],
            "ppd-type": ["postscript"],
        }
    })

    np = get_dummy_gui()
    dev_ipps = cupshelpers.Device(ipps_uri, **{
        "device-class": "network",
        "device-info": "driverless",
        "device-id": "MFG:Xerox;MDL:Xerox(R) B235 MFP;CMD:POSTSCRIPT;",
        "device-make-and-model": "Xerox(R) B235 MFP",
    })
    dev_ipps.driverless = True

    dev_lpd = cupshelpers.Device(lpd_uri, **{
        "device-class": "network",
        "device-info": "Xerox B235 MFP",
        "device-id": "MFG:Xerox;MDL:Xerox(R) B235 MFP;CMD:POSTSCRIPT;",
        "device-make-and-model": "Xerox(R) B235 MFP",
    })
    dev_lpd.driverless = False

    np.device = dev_ipps
    np.installed_driver_files = []
    np.searchedfordriverpackages = False
    np.exactdrivermatch = False
    np.id_matched_ppdnames = []
    np.auto_make = ""
    np.auto_model = ""
    np.auto_driver = None
    np.fillDriverList = MagicMock()
    np.fillMakeList = MagicMock()
    np.rbtnNPFoomatic = MagicMock()
    np.on_rbtnNPFoomatic_toggled = MagicMock()
    np.ntbkNewPrinter = MagicMock()

    mock_ppd = MagicMock(spec=cups.PPD)
    mock_nickname = MagicMock()
    mock_nickname.value = "Xerox B235 MFP, driverless, 2.0.0"
    mock_manufacturer = MagicMock()
    mock_manufacturer.value = "Xerox"
    def mock_findAttr(name):
        if name == "NickName":
            return mock_nickname
        if name == "Manufacturer":
            return mock_manufacturer
        return None
    mock_ppd.findAttr = mock_findAttr
    np._validateDriverlessPPD = MagicMock(return_value=mock_ppd)

    np._getPPDs_reply(loader)
    install_func = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)

    # 1. Select IPPS connection and advance
    install_func(np.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1)
    assert np._cached_driverless_ppd_name == ipps_ppd
    assert np.auto_driver == ipps_ppd

    # 2. Go back and select LPD connection of the same physical printer
    np.device = dev_lpd
    np.id_matched_ppdnames = []
    np.auto_driver = None
    np.auto_make = ""
    np.auto_model = ""

    # 3. Advance with LPD connection
    install_func(np.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_INSTALL_METHOD, 0)

    # For the LPD connection, the driverless IPPS PPD must NOT be chosen
    assert np.auto_driver != ipps_ppd
    assert ipps_ppd not in np.id_matched_ppdnames
def _setup_make_list_gui(device_kwargs, auto_make, makes=None):
    gui = newprinter.NewPrinterGUI.__new__(newprinter.NewPrinterGUI)
    if device_kwargs is not None:
        gui.device = cupshelpers.Device('lpd://192.168.1.50/queue', **device_kwargs)
    else:
        gui.device = None
    gui.auto_make = auto_make
    gui.auto_model = ""
    gui.auto_driver = None
    gui.ppds = MagicMock()
    if makes is None:
        makes = ["Generic", "Alps", "Brother", "Canon", "Epson", "HP"]
    gui.ppds.getMakes.return_value = makes
    makes_model = Gtk.ListStore(str, str)
    gui.tvNPMakes = MagicMock()
    gui.tvNPMakes.get_model.return_value = makes_model
    gui.entNPDownloadableDriverSearch = MagicMock()
    return gui, makes_model


def test_fill_make_list_detected_make_preselected():
    """Case 1: Detected make: Canon MF645C, auto_make '' -> Canon selected and scrolled."""
    dev = {"device-class": "network", "device-make-and-model": "Canon MF645C", "device-id": "MFG:Canon;MDL:MF645C;"}
    gui, model = _setup_make_list_gui(dev, "")
    gui.fillMakeList()

    cursor_path = gui.tvNPMakes.set_cursor.call_args[0][0]
    idx = cursor_path.get_indices()[0]
    assert model[idx][1] == "Canon"
    gui.tvNPMakes.scroll_to_cell.assert_called_with(cursor_path, None, True, 0.5, 0.5)


def test_fill_make_list_generic_recommended_selects_detected_make():
    """Case 2: Generic-recommended: Canon MF645C, auto_make 'Generic' -> Canon selected."""
    dev = {"device-class": "network", "device-make-and-model": "Canon MF645C", "device-id": "MFG:Canon;MDL:MF645C;"}
    gui, model = _setup_make_list_gui(dev, "Generic")
    gui.fillMakeList()

    cursor_path = gui.tvNPMakes.set_cursor.call_args[0][0]
    idx = cursor_path.get_indices()[0]
    assert model[idx][1] == "Canon"
    gui.tvNPMakes.scroll_to_cell.assert_called_with(cursor_path, None, True, 0.5, 0.5)


def test_fill_make_list_unavailable_make_keeps_generic():
    """Case 3: Unavailable: empty or Unknown make -> first row (Generic) unchanged."""
    dev = {"device-class": "network", "device-make-and-model": "Unknown", "device-id": ""}
    gui, model = _setup_make_list_gui(dev, "")
    gui.fillMakeList()

    cursor_path = gui.tvNPMakes.set_cursor.call_args[0][0]
    assert not cursor_path.get_indices() or cursor_path.get_indices() == [0]
    gui.tvNPMakes.scroll_to_cell.assert_called_with(0, None, True, 0.0, 0.0)


def test_fill_make_list_not_in_list_keeps_generic():
    """Case 4: Not in list: CustomBrand 1000 -> first row (Generic) unchanged."""
    dev = {"device-class": "network", "device-make-and-model": "CustomBrand 1000", "device-id": "MFG:CustomBrand;MDL:1000;"}
    gui, model = _setup_make_list_gui(dev, "")
    gui.fillMakeList()

    cursor_path = gui.tvNPMakes.set_cursor.call_args[0][0]
    assert not cursor_path.get_indices() or cursor_path.get_indices() == [0]
    gui.tvNPMakes.scroll_to_cell.assert_called_with(0, None, True, 0.0, 0.0)


def test_fill_make_list_case_normalization():
    """Case 5: Normalization: CANON MF645C -> Canon selected."""
    dev = {"device-class": "network", "device-make-and-model": "CANON MF645C", "device-id": "MFG:CANON;MDL:MF645C;"}
    gui, model = _setup_make_list_gui(dev, "")
    gui.fillMakeList()

    cursor_path = gui.tvNPMakes.set_cursor.call_args[0][0]
    idx = cursor_path.get_indices()[0]
    assert model[idx][1] == "Canon"
    gui.tvNPMakes.scroll_to_cell.assert_called_with(cursor_path, None, True, 0.5, 0.5)


def test_fill_make_list_longest_prefix_match():
    """Longest prefix: Hewlett-Packard HP LaserJet with makes containing HP and Hewlett-Packard -> Hewlett-Packard selected."""
    dev = {"device-class": "network", "device-make-and-model": "Hewlett-Packard HP LaserJet 4000", "device-id": ""}
    gui, model = _setup_make_list_gui(
        dev, "",
        makes=["Generic", "Brother", "Canon", "HP", "Hewlett-Packard", "Xerox"]
    )
    gui.fillMakeList()

    cursor_path = gui.tvNPMakes.set_cursor.call_args[0][0]
    idx = cursor_path.get_indices()[0]
    assert model[idx][1] == "Hewlett-Packard"
    gui.tvNPMakes.scroll_to_cell.assert_called_with(cursor_path, None, True, 0.5, 0.5)


def test_fill_make_list_prefix_match_no_mfg_needed():
    """Xerox(R) B235 MFP with no device-id/MFG -> Xerox selected by prefix."""
    dev = {"device-class": "network",
           "device-make-and-model": "Xerox(R) B235 MFP",
           "device-id": ""}
    gui, model = _setup_make_list_gui(
        dev, "",
        makes=["Generic", "Alps", "Brother", "Canon", "Epson", "HP", "Xerox"]
    )
    gui.fillMakeList()

    cursor_path = gui.tvNPMakes.set_cursor.call_args[0][0]
    idx = cursor_path.get_indices()[0]
    assert model[idx][1] == "Xerox"
    gui.tvNPMakes.scroll_to_cell.assert_called_with(cursor_path, None, True, 0.5, 0.5)


def test_fill_make_list_properties_change_driverless_xerox_simulation():
    """Properties -> Change Make and Model with simulated Xerox driverless printer -> Xerox selected."""
    dev = {"device-class": "network",
           "device-make-and-model": "Xerox B235 MFP, driverless, cups-filters 1.28.17",
           "device-id": ""}
    gui, model = _setup_make_list_gui(
        dev, "Generic",
        makes=["Generic", "Alps", "Brother", "Canon", "Epson", "HP", "Xerox"]
    )
    gui.fillMakeList()

    cursor_path = gui.tvNPMakes.set_cursor.call_args[0][0]
    idx = cursor_path.get_indices()[0]
    assert model[idx][1] == "Xerox"
    gui.tvNPMakes.scroll_to_cell.assert_called_with(cursor_path, None, True, 0.5, 0.5)


def test_fill_make_list_real_recommended_make_preserved_when_no_prefix_match():
    """A valid real auto_make remains selected when there is no matching make-and-model prefix."""
    dev = {"device-class": "network", "device-make-and-model": "CustomBrand 1000", "device-id": ""}
    gui, model = _setup_make_list_gui(dev, "Brother")
    gui.fillMakeList()

    cursor_path = gui.tvNPMakes.set_cursor.call_args[0][0]
    idx = cursor_path.get_indices()[0]
    assert model[idx][1] == "Brother"
    gui.tvNPMakes.scroll_to_cell.assert_called_with(cursor_path, None, True, 0.5, 0.5)


def test_fill_make_list_fallback_to_auto_make_when_no_make_and_model():
    """When device has no make_and_model, fallback to valid auto_make (e.g. Brother)."""
    gui, model = _setup_make_list_gui(None, "Brother")
    gui.fillMakeList()

    cursor_path = gui.tvNPMakes.set_cursor.call_args[0][0]
    idx = cursor_path.get_indices()[0]
    assert model[idx][1] == "Brother"
    gui.tvNPMakes.scroll_to_cell.assert_called_with(cursor_path, None, True, 0.5, 0.5)


def test_fill_make_list_auto_make_not_in_list_no_detected_make_keeps_generic():
    """4. auto_make not in list and no detected make -> Generic."""
    dev = {"device-class": "network",
           "device-make-and-model": "Unknown",
           "device-id": ""}
    gui, model = _setup_make_list_gui(dev, "CustomBrand")
    gui.fillMakeList()

    cursor_path = gui.tvNPMakes.set_cursor.call_args[0][0]
    assert not cursor_path.get_indices() or cursor_path.get_indices() == [0]
    gui.tvNPMakes.scroll_to_cell.assert_called_with(0, None, True, 0.0, 0.0)


def test_fill_make_list_orig_ppd_fallback_model_name():
    """When device has empty make_and_model, fillMakeList falls back to orig_ppd ModelName."""
    dev = {"device-class": "network", "device-make-and-model": "", "device-id": ""}
    gui, model = _setup_make_list_gui(
        dev, "",
        makes=["Generic", "Brother", "Canon", "HP", "Xerox"]
    )
    class FakePPD:
        def findAttr(self, name):
            class Attr:
                pass
            a = Attr()
            if name == "ModelName":
                a.value = "Xerox Printer"
                return a
            return None
    gui.orig_ppd = FakePPD()
    gui.fillMakeList()

    cursor_path = gui.tvNPMakes.set_cursor.call_args[0][0]
    idx = cursor_path.get_indices()[0]
    assert model[idx][1] == "Xerox"
    gui.tvNPMakes.scroll_to_cell.assert_called_with(cursor_path, None, True, 0.5, 0.5)


def test_fill_make_list_orig_ppd_fallback_manufacturer():
    """When device make_and_model does not match, fillMakeList falls back to orig_ppd Manufacturer."""
    dev = {"device-class": "network", "device-make-and-model": "", "device-id": ""}
    gui, model = _setup_make_list_gui(
        dev, "",
        makes=["Generic", "Brother", "Canon", "HP", "Xerox"]
    )
    class FakePPD:
        def findAttr(self, name):
            class Attr:
                pass
            a = Attr()
            if name == "ModelName":
                a.value = "CustomLaser 2000"
                return a
            elif name == "Manufacturer":
                a.value = "Xerox"
                return a
            return None
    gui.orig_ppd = FakePPD()
    gui.fillMakeList()

    cursor_path = gui.tvNPMakes.set_cursor.call_args[0][0]
    idx = cursor_path.get_indices()[0]
    assert model[idx][1] == "Xerox"
    gui.tvNPMakes.scroll_to_cell.assert_called_with(cursor_path, None, True, 0.5, 0.5)


def test_fit_none_fallback_uses_detected_xerox_make():
    """A non-matching HP fallback must not override detected Xerox."""
    np = get_dummy_gui()
    np.device = cupshelpers.Device(
        "lpd://192.168.1.50/queue",
        **{"device-class": "network",
           "device-make-and-model": "Xerox B235",
           "device-id": "MFG:Xerox;MDL:B235;"}
    )
    np.device.driverless = False
    np.ppds = MagicMock()
    np.ppds.FIT_NONE = "none"
    np.ppds.getInfoFromPPDName.return_value = {
        "ppd-make-and-model": ["HP LaserJet Postscript"]
    }
    np.fillDriverList = MagicMock()
    np.fillMakeList = MagicMock()

    real_search = newprinter.NewPrinterGUI._installPrinterOrSearchForDriver.__get__(np)
    real_search(np.device.id, "postscript-hp:0/ppd/hp.ppd", "none", 0, 1)

    assert np.auto_make == "Xerox"
    assert np.auto_driver is None


def test_driverless_ppd_cache_no_leak_between_devices(monkeypatch, tmp_path):
    """Verify driverless PPD cache does not leak between Xerox and Broken Xerox."""
    import cups
    np = get_dummy_gui()
    np._searching_stack = MagicMock()
    np._searching_spinner = MagicMock()
    np._searching_label = MagicMock()
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = np.PAGE_SELECT_DEVICE
    np.btnNPForward = MagicMock()
    np.btnNPBack = MagicMock()
    np.btnNPApply = MagicMock()
    np.btnNPCancel = MagicMock()
    np.spinner = MagicMock()
    np.spinner_count = 0

    xerox_file = str(tmp_path / "xerox.ppd")
    broken_file = str(tmp_path / "broken.ppd")
    with open(xerox_file, "w") as f:
        f.write("*PPD-Adobe: \"4.3\"\n*ModelName: \"Xerox B235\"\n*NickName: \"Xerox B235\"\n")
    with open(broken_file, "w") as f:
        f.write("*PPD-Adobe: \"4.3\"\n*ModelName: \"Broken Xerox B235\"\n*NickName: \"Broken Xerox B235\"\n")

    def mock_get_server_ppd(name):
        # Create temp copies because _validateDriverlessPPD unlinks them
        t = str(tmp_path / f"tmp_{len(tmp_copies)}.ppd")
        tmp_copies.append(t)
        src = broken_file if "Broken" in name or "broken" in name else xerox_file
        with open(src) as f_in, open(t, "w") as f_out:
            f_out.write(f_in.read())
        return t

    tmp_copies = []
    np.cups = MagicMock()
    np.cups.getServerPPD = MagicMock(side_effect=mock_get_server_ppd)

    xerox_uri = "ipp://xerox.local/ipp/print"
    broken_uri = "ipp://broken-xerox.local/ipp/print"
    xerox_ppd = f"driverless:{xerox_uri}"
    broken_ppd = f"driverless:{broken_uri}"

    # 1. Select Xerox
    dev_xerox = cupshelpers.Device(xerox_uri, **{"device-class": "network", "device-make-and-model": "Xerox B235"})
    dev_xerox.driverless = True
    np.device = dev_xerox

    ppd_xerox = np._validateDriverlessPPD(xerox_ppd)
    assert ppd_xerox is not None
    np._cached_driverless_ppd = ppd_xerox
    np._cached_driverless_ppd_name = xerox_ppd

    # 2. Select Broken Xerox without cache clear: must NOT match cached name
    dev_broken = cupshelpers.Device(broken_uri, **{"device-class": "network", "device-make-and-model": "Broken Xerox B235"})
    dev_broken.driverless = True
    np.device = dev_broken

    ppd_broken = np._validateDriverlessPPD(broken_ppd)
    assert ppd_broken is not None
    assert ppd_broken != ppd_xerox

    # 3. Simulate Back -> Broken Xerox -> Xerox with cursor reset
    np._cached_driverless_ppd = None
    np._cached_driverless_ppd_name = None
    np.device = dev_broken
    ppd_b = np._validateDriverlessPPD(broken_ppd)
    np._cached_driverless_ppd = ppd_b
    np._cached_driverless_ppd_name = broken_ppd

    # Back -> Xerox
    np._cached_driverless_ppd = None
    np._cached_driverless_ppd_name = None
    np.device = dev_xerox
    ppd_x = np._validateDriverlessPPD(xerox_ppd)
    assert ppd_x is not None


def test_driverless_ppd_validation_cancellation(tmp_path):
    """Verify that cancelling during validation cleanly returns None."""
    np = get_dummy_gui()
    np.ntbkNewPrinter = MagicMock()
    np.btnNPForward = MagicMock()
    np.btnNPBack = MagicMock()
    np.btnNPApply = MagicMock()
    np.btnNPCancel = MagicMock()
    np.spinner = MagicMock()
    np.spinner_count = 0

    tfile = str(tmp_path / "cancel_test.ppd")
    with open(tfile, "w") as f:
        f.write("*PPD-Adobe: \"4.3\"\n*ModelName: \"Test\"\n")

    def mock_get_server_ppd(name):
        np._cancelled = True
        return tfile

    np.cups = MagicMock()
    np.cups.getServerPPD = MagicMock(side_effect=mock_get_server_ppd)

    result = np._validateDriverlessPPD("driverless:ipp://test/ipp/print")
    assert result is None
    import os
    assert not os.path.exists(tfile)


def test_apply_printer_creation_sync_wrapper_and_error_handling():
    """Verify Apply wraps addPrinter via _run_blocking, disables double-click, and handles errors."""
    import cups
    np = get_dummy_gui()
    np.dialog_mode = "printer"
    np.ppd = "foomatic:HP-LaserJet_1200-pxlmono.ppd"
    np.options = {}
    np.entNPName = MagicMock()
    np.entNPName.get_text.return_value = "TestPrinter"
    np.entNPLocation = MagicMock()
    np.entNPLocation.get_text.return_value = "Office"
    np.entNPDescription = MagicMock()
    np.entNPDescription.get_text.return_value = "HP LaserJet"
    np.isSharedCbx = MagicMock()
    np.isSharedCbx.get_active.return_value = False
    np.device = cupshelpers.Device("ipp://test.local/ipp/print")
    np.NewPrinterWindow = MagicMock()

    np.ntbkNewPrinter = MagicMock()
    np.btnNPForward = MagicMock()
    np.btnNPBack = MagicMock()
    np.btnNPApply = MagicMock()
    np.btnNPCancel = MagicMock()
    np.spinner = MagicMock()
    np.spinner_count = 0
    np.show_IPP_Error = MagicMock()
    np.setNPButtons = MagicMock()
    np.emit = MagicMock()

    # Track sensitivity calls on btnNPApply
    sensitivity_history = []
    np.btnNPApply.set_sensitive.side_effect = lambda val: sensitivity_history.append(val)

    # 1. Successful apply
    np._run_blocking = MagicMock(return_value=None)
    with patch("cupshelpers.activateNewPrinter") as mock_activate:
        np.on_btnNPApply_clicked(np.btnNPApply)
        assert False in sensitivity_history  # Disabled during run
        np._run_blocking.assert_called()
        mock_activate.assert_called_with(np.cups, "TestPrinter")
        np.emit.assert_called_with("printer-added", "TestPrinter")

    # 2. Failure with IPPError: show_IPP_Error called, buttons re-enabled
    sensitivity_history.clear()
    np.device = cupshelpers.Device("ipp://test.local/ipp/print")
    np._run_blocking = MagicMock(side_effect=cups.IPPError(cups.IPP_NOT_AUTHORIZED, "Not authorized"))
    np.on_btnNPApply_clicked(np.btnNPApply)
    np.show_IPP_Error.assert_called_with(cups.IPP_NOT_AUTHORIZED, "Not authorized")
    np.setNPButtons.assert_called()

    # 3. Cancellation mid-apply: no signals emitted, no activateNewPrinter
    np.device = cupshelpers.Device("ipp://test.local/ipp/print")
    np.emit.reset_mock()
    def mock_cancel_blocking(*args, **kwargs):
        np._cancelled = True
        return None
    np._run_blocking = MagicMock(side_effect=mock_cancel_blocking)
    with patch("cupshelpers.activateNewPrinter") as mock_activate:
        np.on_btnNPApply_clicked(np.btnNPApply)
        mock_activate.assert_not_called()
        np.emit.assert_not_called()


def test_broken_xerox_driverless_make_selection():
    """Verify 'Broken Xerox B235' with unknown make defaults to Generic with no recommended driver."""
    # 1. Normal Xerox scenario: Xerox is known make, selects and recommends Xerox
    np_normal = get_dummy_gui()
    np_normal.ppds = MagicMock()
    np_normal.ppds.ppds = {}
    np_normal.ppds.getMakes.return_value = ["Generic", "Brother", "Canon", "HP", "Xerox"]
    normal_makes_model = Gtk.ListStore(str, str)
    np_normal.tvNPMakes = MagicMock()
    np_normal.tvNPMakes.get_model.return_value = normal_makes_model
    np_normal.fillDriverList = MagicMock()
    np_normal.entNPDownloadableDriverSearch = MagicMock()
    normal_uri = "ipp://Xerox-B235.local/"
    np_normal.device = cupshelpers.Device(
        normal_uri,
        **{"device-info": "driverless",
           "device-id": "MFG:Xerox;MDL:B235 MFP;",
           "device-make-and-model": "Xerox B235 MFP"}
    )
    np_normal.device.driverless = True
    mock_ppd = MagicMock(spec=cups.PPD)
    def mock_find_attr(name):
        attr = MagicMock()
        if name == "NickName":
            attr.value = "Xerox B235 MFP, driverless, cups-filters 2.0.0"
            return attr
        elif name == "Manufacturer":
            attr.value = "Xerox"
            return attr
        return None
    mock_ppd.findAttr.side_effect = mock_find_attr
    np_normal.ppds.getInfoFromPPDName.return_value = {
        'ppd-make-and-model': ['Xerox B235 MFP, driverless, cups-filters 2.0.0']
    }
    np_normal._validateDriverlessPPD = MagicMock(return_value=mock_ppd)

    real_install_normal = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np_normal)
    real_install_normal(np_normal.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1)

    assert np_normal.auto_make == "Xerox"

    real_fill_normal = newprinter.NewPrinterGUI.fillMakeList.__get__(np_normal)
    real_fill_normal()

    normal_make_rows = [row[0] for row in normal_makes_model]
    assert any("Xerox" in r and "recommended" in r for r in normal_make_rows)

    # Select Xerox in tvNPMakes (trigger cursor changed -> fillModelList)
    np_normal.models_liststore = Gtk.ListStore(str, str)
    np_normal.models_filter = np_normal.models_liststore.filter_new()
    np_normal.entryNPModelsSearch = MagicMock()
    np_normal.tvNPModels = MagicMock()
    np_normal.ppds.getModels.return_value = ["B235 MFP", "Phaser 3020"]
    np_normal.fillModelList = newprinter.NewPrinterGUI.fillModelList.__get__(np_normal)

    xerox_idx = [i for i, row in enumerate(normal_makes_model) if row[1] == "Xerox"][0]
    np_normal.tvNPMakes.get_cursor.return_value = (Gtk.TreePath((xerox_idx,)), None)
    real_cursor_changed_normal = newprinter.NewPrinterGUI.on_tvNPMakes_cursor_changed.__get__(np_normal)
    real_cursor_changed_normal(np_normal.tvNPMakes)

    assert np_normal.NPMake == "Xerox"
    assert np_normal.recommended_make_selected is True
    normal_model_rows = [row[0] for row in np_normal.models_liststore]
    assert any("B235 MFP" in r and "recommended" in r for r in normal_model_rows)

    # 2. Broken Xerox scenario: MFG: Broken Xerox does not exist in makes list
    np_broken = get_dummy_gui()

    broken_uri = "ipps://Broken-Xerox-B235.local/"
    broken_ppdname = f"driverless:{broken_uri}"
    broken_cups_entry = {
        "ppd-make": ["Broken Xerox"],
        "ppd-make-and-model": ["Broken Xerox B235 MFP, driverless, cups-filters 2.0.0"],
        "ppd-device-id": ["MFG:Broken Xerox;MDL:Broken B235;CMD:PCLM;"],
        "ppd-type": ["pdf"],
        "ppd-natural-language": ["en"],
    }
    generic_entry = {
        "ppd-make": ["Generic"],
        "ppd-make-and-model": ["Generic PostScript Printer"],
        "ppd-device-id": [""],
        "ppd-type": ["postscript"],
        "ppd-natural-language": ["en"],
    }
    xerox_entry = {
        "ppd-make": ["Xerox"],
        "ppd-make-and-model": ["Xerox Phaser 3020"],
        "ppd-device-id": [""],
        "ppd-type": ["postscript"],
        "ppd-natural-language": ["en"],
    }
    ppds_fixture = {
        broken_ppdname: broken_cups_entry,
        "foomatic:Generic-PostScript.ppd": generic_entry,
        "foomatic:Xerox-Phaser_3020.ppd": xerox_entry,
    }
    np_broken.ppds = cupshelpers.ppds.PPDs(ppds_fixture)
    np_broken.driverless_ppds = {broken_ppdname: broken_cups_entry}
    np_broken.device = cupshelpers.Device(
        broken_uri,
        **{"device-info": "driverless",
           "device-id": "MFG:Broken Xerox;MDL:B235 MFP;CMD:PCLM;",
           "device-make-and-model": "Broken Xerox B235 MFP"}
    )
    np_broken.device.driverless = True
    np_broken.installed_driver_files = []
    np_broken.searchedfordriverpackages = False
    np_broken._validateDriverlessPPD = MagicMock(return_value=None)
    makes_model = Gtk.ListStore(str, str)
    np_broken.tvNPMakes = MagicMock()
    np_broken.tvNPMakes.get_model.return_value = makes_model
    np_broken.tvNPMakes.get_cursor.return_value = (None, None)
    np_broken.fillDriverList = MagicMock()
    np_broken.entNPDownloadableDriverSearch = MagicMock()

    real_install_broken = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np_broken)
    real_install_broken(np_broken.device.id, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1)

    # auto_make and auto_model must preserve detected manufacturer/model (Broken Xerox / B235 MFP)
    assert np_broken.auto_make == "Broken Xerox"
    assert np_broken.auto_model == "B235 MFP"
    assert np_broken.device._driverless_failed is True

    # Test fillMakeList selection
    real_fill = newprinter.NewPrinterGUI.fillMakeList.__get__(np_broken)
    real_fill()

    make_rows = [row[0] for row in makes_model]
    # No "Broken" or "Broken Xerox" row in Make list
    assert not any("Broken" in r for r in make_rows)
    # Nothing marked recommended
    assert not any("(recommended)" in r for r in make_rows)
    # Cursor lands on Generic (row 0)
    cursor_calls = np_broken.tvNPMakes.set_cursor.call_args_list
    assert cursor_calls, "set_cursor was not called"
    last_cursor_path = cursor_calls[-1][0][0]
    iter_at_cursor = makes_model.get_iter(last_cursor_path)
    assert makes_model.get_value(iter_at_cursor, 1) == "Generic"

    # Select make in tvNPMakes (Generic) and trigger cursor changed -> fillModelList runs with no exception
    np_broken.models_liststore = Gtk.ListStore(str, str)
    np_broken.models_filter = np_broken.models_liststore.filter_new()
    np_broken.entryNPModelsSearch = MagicMock()
    np_broken.tvNPModels = MagicMock()
    np_broken.ppds.getModels = MagicMock(return_value=["Generic PostScript Printer"])
    np_broken.fillModelList = newprinter.NewPrinterGUI.fillModelList.__get__(np_broken)
    np_broken.tvNPMakes.get_cursor.return_value = (last_cursor_path, None)

    real_cursor_changed_broken = newprinter.NewPrinterGUI.on_tvNPMakes_cursor_changed.__get__(np_broken)
    real_cursor_changed_broken(np_broken.tvNPMakes)

    assert np_broken.NPMake == "Generic"
    assert not np_broken.recommended_make_selected

    # Select another make (e.g. Xerox) -> fillModelList runs with no exception
    xerox_idx = [i for i, row in enumerate(makes_model) if row[1] == "Xerox"][0]
    np_broken.tvNPMakes.get_cursor.return_value = (Gtk.TreePath((xerox_idx,)), None)
    real_cursor_changed_broken(np_broken.tvNPMakes)
    assert np_broken.NPMake == "Xerox"
    assert not np_broken.recommended_make_selected


def test_back_button_during_driverless_ppd_validation_abandons_operation():
    """Verify clicking Back during driverless validation marks op abandoned and drops late result."""
    np = get_dummy_gui()
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE
    np.btnNPForward = MagicMock()
    np.btnNPBack = MagicMock()
    np.btnNPApply = MagicMock()
    np.btnNPCancel = MagicMock()
    np.device = cupshelpers.Device("ipp://test.local/ipp/print")
    np.device.driverless = True

    # Simulate Back clicked while _run_blocking is active
    def mock_blocking(op, *args, **kwargs):
        np._blocking_operation_in_flight = True
        np.on_btnNPBack_clicked(np.btnNPBack)
        np._blocking_operation_in_flight = False
        return "/tmp/fake_ppd"

    np._run_blocking = mock_blocking
    np.nextNPTab = MagicMock()

    # Call _validateDriverlessPPD with Back clicked mid-operation
    result = np._validateDriverlessPPD("driverless:ipp://test.local/ipp/print")

    # Late result is dropped
    assert result is None
    # Back button triggered nextNPTab(-1)
    np.nextNPTab.assert_called_with(-1)


def test_back_button_during_apply_abandons_printer_creation():
    """Verify clicking Back during Apply drops late printer creation and does not activate queue."""
    np = get_dummy_gui()
    np.dialog_mode = "printer"
    np.entNPName = MagicMock()
    np.entNPName.get_text.return_value = "TestPrinter"
    np.entNPLocation = MagicMock()
    np.entNPLocation.get_text.return_value = "Desk"
    np.entNPDescription = MagicMock()
    np.entNPDescription.get_text.return_value = "Test Desc"
    np.isSharedCbx = MagicMock()
    np.isSharedCbx.get_active.return_value = False
    np.ppd = None
    np.device = cupshelpers.Device("ipp://test.local/ipp/print")
    np.btnNPApply = MagicMock()
    np.btnNPBack = MagicMock()
    np.nextNPTab = MagicMock()
    np.emit = MagicMock()
    np.setNPButtons = MagicMock()

    # Simulate Back clicked during apply
    def mock_blocking(op, *args, **kwargs):
        np._blocking_operation_in_flight = True
        np.on_btnNPBack_clicked(np.btnNPBack)
        np._blocking_operation_in_flight = False
        return None

    np._run_blocking = mock_blocking

    with patch("cupshelpers.activateNewPrinter") as mock_activate:
        np.on_btnNPApply_clicked(np.btnNPApply)
        # Should NOT activate printer or emit printer-added
        mock_activate.assert_not_called()
        np.emit.assert_not_called()
        # Back navigation happened
        np.nextNPTab.assert_called_with(-1)


def test_centered_overlay_spinner_during_apply():
    """Verify centered overlay spinner is used and visible on non-device pages (such as Apply)."""
    np = get_dummy_gui()
    np.PAGE_SELECT_DEVICE = 0
    np.PAGE_APPLY = 5
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = np.PAGE_APPLY

    np._overlay_vbox = MagicMock()
    np._overlay_spinner = MagicMock()
    np._overlay_label = MagicMock()
    np._searching_stack = MagicMock()
    np._searching_spinner = MagicMock()
    np._searching_label = MagicMock()

    # On Apply page, _show_searching_spinner uses overlay
    np._show_searching_spinner("Applying changes")
    np._overlay_label.set_markup.assert_called_with("<b>Applying changes</b>")
    np._overlay_spinner.show.assert_called()
    np._overlay_spinner.start.assert_called()
    np._overlay_vbox.show.assert_called()
    np._searching_spinner.start.assert_not_called()

    # _hide_searching_spinner stops and hides overlay
    np._hide_searching_spinner()
    np._overlay_spinner.stop.assert_called()
    np._overlay_vbox.hide.assert_called()


def test_dialog_opened_notebook_visible_and_overlay_spinner_hidden():
    """Verify that after opening the New Printer dialog, the notebook and overlay
    are visible and the overlay spinner box starts hidden."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    import newprinter
    np = newprinter.NewPrinterGUI()
    np.cups = MagicMock()
    np.cups.getPrinters.return_value = {}
    np.init("printer")

    # Dialog window is visible
    assert np.NewPrinterWindow.get_visible() is True

    # The overlay and notebook must be visible
    assert np._overlay is not None
    assert np._overlay.get_visible() is True
    assert np.ntbkNewPrinter.is_visible() is True

    # Active notebook page must be visible
    current_page = np.ntbkNewPrinter.get_nth_page(np.ntbkNewPrinter.get_current_page())
    assert current_page.is_visible() is True

    # Overlay spinner box must start hidden
    assert np._overlay_vbox.get_visible() is False
    assert np._overlay_vbox.is_visible() is False


def _driverless_resolution_gui(advertisements):
    np = get_dummy_gui()
    normal_ppds = cupshelpers.ppds.PPDs({
        "foomatic:Generic-PostScript.ppd": {
            "ppd-make": ["Generic"],
            "ppd-make-and-model": ["Generic PostScript Printer"],
            "ppd-device-id": [""],
            "ppd-type": ["postscript"],
            "ppd-natural-language": ["en"],
        },
        "foomatic:Xerox-Legacy.ppd": {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox B235 MFP Legacy"],
            "ppd-device-id": [""],
            "ppd-type": ["postscript"],
            "ppd-natural-language": ["en"],
        },
    })
    loader = MagicMock()
    loader.get_error.return_value = None
    loader.get_ppds.return_value = normal_ppds
    loader.get_driverless_ppds.return_value = advertisements
    loader.get_ppdsmatch_result.return_value = None
    loader._jockey_has_answered = False
    newprinter.NewPrinterGUI._getPPDs_reply.__get__(np)(loader)

    np.installed_driver_files = []
    np.searchedfordriverpackages = True
    np.remotecupsqueue = False
    np.fillDriverList = MagicMock()
    np.fillMakeList = MagicMock()
    np.entNPDownloadableDriverSearch = MagicMock()
    np.tvNPMakes = MagicMock()
    np.tvNPMakes.get_model.return_value = Gtk.ListStore(str, str)
    np.tvNPMakes.get_cursor.return_value = (None, None)
    return np


def _driverless_xerox_device(uri):
    device = cupshelpers.Device(
        uri,
        **{"device-info": "driverless",
           "device-id": "MFG:Xerox;MDL:B235 MFP;CMD:PCLM;",
           "device-make-and-model": "Xerox B235 MFP"})
    device.driverless = False
    return device


def _validated_xerox_ppd():
    ppd = MagicMock(spec=cups.PPD)

    def find_attr(name):
        attr = MagicMock()
        if name in ("NickName", "ShortNickName"):
            attr.value = "Xerox B235 MFP, driverless, cups-filters 2.0.0"
            return attr
        if name == "Manufacturer":
            attr.value = "Xerox"
            return attr
        return None

    ppd.findAttr.side_effect = find_attr
    return ppd


def _run_selected_printer_resolution(np, device):
    np.device = device
    np._validateDriverlessPPD = MagicMock(
        side_effect=lambda ppdname: (
            (_validated_xerox_ppd()
             if "Broken" not in ppdname else None)
            if ppdname == "driverless:%s" % device.uri
            else None))
    install = newprinter.NewPrinterGUI._installPrinterFromDeviceID.__get__(np)
    install(device.id, newprinter.NewPrinterGUI.PAGE_SELECT_DEVICE, 1)
    return np._validateDriverlessPPD


def test_only_xerox_advertisement_resolves_selected_xerox():
    xerox_uri = "ipps://Xerox-B235.local/"
    xerox_ppd = "driverless:%s" % xerox_uri
    np = _driverless_resolution_gui({xerox_ppd: {
        "ppd-make": ["Xerox"],
        "ppd-make-and-model": ["Xerox B235 MFP, driverless, cups-filters 2.0.0"],
        "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;CMD:PCLM;"],
        "ppd-type": ["pdf"],
        "ppd-natural-language": ["en"],
    }})

    validate = _run_selected_printer_resolution(
        np, _driverless_xerox_device(xerox_uri))

    assert [call.args[0] for call in validate.call_args_list] == [xerox_ppd]
    assert np.auto_driver == xerox_ppd
    assert np.auto_make == "Xerox"


def test_broken_xerox_advertisement_never_enters_selected_xerox_resolution():
    broken_uri = "ipps://Broken-Xerox-B235.local/"
    xerox_uri = "ipps://Xerox-B235.local/"
    broken_ppd = "driverless:%s" % broken_uri
    xerox_ppd = "driverless:%s" % xerox_uri
    shared_advertisements = {
        broken_ppd: {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox B235 MFP, broken simulator"],
            "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;CMD:PCLM;"],
            "ppd-type": ["pdf"],
            "ppd-natural-language": ["en"],
        },
        xerox_ppd: {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox B235 MFP, driverless, cups-filters 2.0.0"],
            "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;CMD:PCLM;"],
            "ppd-type": ["pdf"],
            "ppd-natural-language": ["en"],
        },
    }
    np = _driverless_resolution_gui(shared_advertisements)
    assert set(np.driverless_ppds) == {broken_ppd, xerox_ppd}
    assert broken_ppd not in np.ppds.ppds

    # Simulate a previously validated entry left in the shared PPD catalog.
    np._add_validated_driverless_ppd_to_catalog(broken_ppd)
    ordered_candidates = []
    real_order = np.ppds.orderPPDNamesByPreference

    def record_ordered_candidates(ppdnames, *args, **kwargs):
        ordered_candidates.extend(ppdnames)
        return real_order(ppdnames, *args, **kwargs)

    np.ppds.orderPPDNamesByPreference = record_ordered_candidates
    validate = _run_selected_printer_resolution(
        np, _driverless_xerox_device(xerox_uri))

    assert broken_ppd not in ordered_candidates
    assert [call.args[0] for call in validate.call_args_list] == [xerox_ppd]
    assert np.auto_driver == xerox_ppd
    assert np.auto_make == "Xerox"
    assert getattr(np.device, "_driverless_failed", False) is False


def test_xerox_candidate_does_not_enter_selected_broken_xerox_resolution():
    broken_uri = "ipps://Broken-Xerox-B235.local/"
    xerox_uri = "ipps://Xerox-B235.local/"
    broken_ppd = "driverless:%s" % broken_uri
    xerox_ppd = "driverless:%s" % xerox_uri
    shared_advertisements = {
        broken_ppd: {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox B235 MFP, broken simulator"],
            "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;CMD:PCLM;"],
            "ppd-type": ["pdf"],
            "ppd-natural-language": ["en"],
        },
        xerox_ppd: {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox B235 MFP, driverless, cups-filters 2.0.0"],
            "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;CMD:PCLM;"],
            "ppd-type": ["pdf"],
            "ppd-natural-language": ["en"],
        },
    }
    np = _driverless_resolution_gui(shared_advertisements)
    np._add_validated_driverless_ppd_to_catalog(xerox_ppd)
    ordered_candidates = []
    real_order = np.ppds.orderPPDNamesByPreference

    def record_ordered_candidates(ppdnames, *args, **kwargs):
        ordered_candidates.extend(ppdnames)
        return real_order(ppdnames, *args, **kwargs)

    np.ppds.orderPPDNamesByPreference = record_ordered_candidates
    validate = _run_selected_printer_resolution(
        np, _driverless_xerox_device(broken_uri))

    assert xerox_ppd not in ordered_candidates
    assert [call.args[0] for call in validate.call_args_list] == [broken_ppd]
    assert getattr(np.device, "_driverless_failed", False) is True


def test_new_selection_resets_resolution_state_and_scopes_to_new_device():
    uris = [
        "ipps://Printer-A.local/",
        "ipps://Xerox-B235.local/",
        "ipps://Printer-C.local/",
    ]
    advertisements = {
        "driverless:%s" % uri: {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox B235 MFP, driverless"],
            "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;CMD:PCLM;"],
            "ppd-type": ["pdf"],
            "ppd-natural-language": ["en"],
        }
        for uri in uris
    }
    np = _driverless_resolution_gui(advertisements)
    np._add_validated_driverless_ppd_to_catalog("driverless:%s" % uris[0])
    np._add_validated_driverless_ppd_to_catalog("driverless:%s" % uris[1])
    np.auto_driver = "driverless:%s" % uris[1]
    np.auto_make = "Stale make"
    np.auto_model = "Stale model"
    np.id_matched_ppdnames = ["stale"]
    np._cached_driverless_ppd = object()
    np._cached_driverless_ppd_name = "driverless:%s" % uris[1]

    selected = _driverless_xerox_device(uris[2])
    np.tvNPDeviceURIs = MagicMock()
    np.tvNPDeviceURIs.get_cursor.return_value = (0, None)
    device_model = MagicMock()
    device_model.get_iter.return_value = "iter-c"
    device_model.get_value.return_value = selected
    np.tvNPDeviceURIs.get_model.return_value = device_model
    np.lblNPDeviceDescription = MagicMock()
    np.new_printer_device_tabs = {}
    np.ntbkNPType = MagicMock()
    np.entNPTDevice = MagicMock()
    np.entNPLocation = MagicMock()
    np._host = "localhost"
    np.setNPButtons = MagicMock()

    newprinter.NewPrinterGUI.on_tvNPDeviceURIs_cursor_changed.__get__(np)(
        np.tvNPDeviceURIs)
    ordered_candidates = []
    real_order = np.ppds.orderPPDNamesByPreference

    def record_ordered_candidates(ppdnames, *args, **kwargs):
        ordered_candidates.extend(ppdnames)
        return real_order(ppdnames, *args, **kwargs)

    np.ppds.orderPPDNamesByPreference = record_ordered_candidates
    validate = _run_selected_printer_resolution(np, selected)

    assert np.auto_driver == "driverless:%s" % uris[2]
    assert np.auto_make == "Xerox"
    assert getattr(selected, "_driverless_failed", False) is False
    assert "driverless:%s" % uris[0] not in ordered_candidates
    assert "driverless:%s" % uris[1] not in ordered_candidates
    assert [call.args[0] for call in validate.call_args_list] == [
        "driverless:%s" % uris[2]]


def test_set_wizard_busy_blocks_clicks_without_dimming():
    """Verify _set_wizard_busy uses an overlay EventBox blocker without dimming notebook."""
    np = get_dummy_gui()
    np._overlay = Gtk.Overlay()
    np.ntbkNewPrinter = Gtk.Notebook()
    np._overlay.add(np.ntbkNewPrinter)
    np._overlay_vbox = Gtk.Box()
    np._overlay_spinner = MagicMock()
    np._overlay_label = MagicMock()
    np.btnNPForward = Gtk.Button()
    np.btnNPApply = Gtk.Button()
    np.btnNPCancel = Gtk.Button()
    np.btnNPBack = Gtk.Button()
    np.setNPButtons = MagicMock()

    # Initially notebook is sensitive
    assert np.ntbkNewPrinter.get_sensitive() is True

    # When wizard becomes busy:
    newprinter.NewPrinterGUI._set_wizard_busy(np, True, "Searching")
    # Notebook must NOT be dimmed / set insensitive
    assert np.ntbkNewPrinter.get_sensitive() is True
    # Blocker EventBox is in overlay
    assert getattr(np, '_overlay_blocker', None) is not None
    assert np._overlay_blocker.get_parent() is np._overlay
    assert np._overlay_blocker.get_visible_window() is False
    assert np._overlay_blocker.get_above_child() is True
    # Buttons sensitivity
    assert np.btnNPForward.get_sensitive() is False
    assert np.btnNPApply.get_sensitive() is False
    assert np.btnNPCancel.get_sensitive() is True
    assert np.btnNPBack.get_sensitive() is True

    # When wizard is no longer busy:
    newprinter.NewPrinterGUI._set_wizard_busy(np, False)
    assert np._overlay_blocker.get_parent() is None
    assert np.ntbkNewPrinter.get_sensitive() is True


def test_one_loader_at_a_time_skips_overlay_when_page_loading():
    """Verify overlay spinner is skipped if the page already has its own loader up."""
    np = get_dummy_gui()
    np._overlay_vbox = MagicMock()
    np._overlay_spinner = MagicMock()
    np._overlay_label = MagicMock()

    # Case 1: _driver_ppd_loading is True -> overlay is skipped
    np._driver_ppd_loading = True
    newprinter.NewPrinterGUI._show_searching_spinner(np, "Searching for drivers")
    np._overlay_vbox.show.assert_not_called()
    np._overlay_spinner.show.assert_not_called()
    np._overlay_spinner.start.assert_not_called()

    # Case 2: _driver_ppd_loading is False -> overlay shows with spinner shown & started
    np._driver_ppd_loading = False
    newprinter.NewPrinterGUI._show_searching_spinner(np, "Searching for drivers")
    np._overlay_vbox.show.assert_called_once()
    np._overlay_spinner.show.assert_called_once()
    np._overlay_spinner.start.assert_called_once()


def test_selection_order_xerox_then_broken_xerox():
    """Verify selecting normal Xerox then Broken Xerox correctly transitions to Generic fallback."""
    np = get_dummy_gui()
    xerox_uri = "ipp://xerox.local/"
    broken_uri = "ipps://broken-xerox.local/"
    xerox_ppd = f"driverless:{xerox_uri}"
    broken_ppd = f"driverless:{broken_uri}"

    ppds_dict = {
        "foomatic:Generic-PostScript.ppd": {
            "ppd-make": ["Generic"],
            "ppd-make-and-model": ["Generic PostScript Printer"],
            "ppd-device-id": [""],
            "ppd-type": ["postscript"],
            "ppd-natural-language": ["en"],
        },
        "foomatic:Xerox-Phaser_3020.ppd": {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox Phaser 3020"],
            "ppd-device-id": [""],
            "ppd-type": ["postscript"],
            "ppd-natural-language": ["en"],
        },
        xerox_ppd: {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox B235 MFP, driverless, cups-filters 2.0.0"],
            "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;CMD:PCLM;"],
            "ppd-type": ["pdf"],
            "ppd-natural-language": ["en"],
        },
        broken_ppd: {
            "ppd-make": ["Broken Xerox"],
            "ppd-make-and-model": ["Broken Xerox B235 MFP, driverless, cups-filters 2.0.0"],
            "ppd-device-id": ["MFG:Broken Xerox;MDL:B235 MFP;CMD:PCLM;"],
            "ppd-type": ["pdf"],
            "ppd-natural-language": ["en"],
        },
    }
    np.ppds = cupshelpers.ppds.PPDs(ppds_dict)
    np.driverless_ppds = {
        xerox_ppd: ppds_dict[xerox_ppd],
        broken_ppd: ppds_dict[broken_ppd],
    }

    mock_xerox_ppd = MagicMock(spec=cups.PPD)
    def mock_find_attr(name):
        attr = MagicMock()
        if name in ("NickName", "ModelName"):
            attr.value = "Xerox B235 MFP, driverless, cups-filters 2.0.0"
            return attr
        elif name == "Manufacturer":
            attr.value = "Xerox"
            return attr
        return None
    mock_xerox_ppd.findAttr.side_effect = mock_find_attr

    def mock_validate(name):
        if name == xerox_ppd:
            return mock_xerox_ppd
        return None
    np._validateDriverlessPPD = MagicMock(side_effect=mock_validate)
    np.fillDriverList = MagicMock()
    np.entNPDownloadableDriverSearch = MagicMock()
    np.searchedfordriverpackages = False
    np.installed_driver_files = []
    makes_model_xerox = Gtk.ListStore(str, str)
    np.tvNPMakes = MagicMock()
    np.tvNPMakes.get_model.return_value = makes_model_xerox
    np.tvNPMakes.get_cursor.return_value = (None, None)

    # 1. Select normal Xerox
    dev_xerox = cupshelpers.Device(
        xerox_uri,
        **{"device-info": "driverless",
           "device-id": "MFG:Xerox;MDL:B235 MFP;CMD:PCLM;",
           "device-make-and-model": "Xerox B235 MFP"}
    )
    dev_xerox.driverless = True
    np.device = dev_xerox

    newprinter.NewPrinterGUI._installPrinterFromDeviceID(np, dev_xerox.id, np.PAGE_SELECT_DEVICE, 1)
    assert np.auto_driver == xerox_ppd
    assert np.auto_make == "Xerox"

    makes_model_xerox = Gtk.ListStore(str, str)
    np.tvNPMakes = MagicMock()
    np.tvNPMakes.get_model.return_value = makes_model_xerox
    np.tvNPMakes.get_cursor.return_value = (None, None)
    newprinter.NewPrinterGUI.fillMakeList(np)
    make_rows_xerox = [row[0] for row in makes_model_xerox]
    assert any("Xerox" in r and "recommended" in r for r in make_rows_xerox)

    # 2. Switch to Broken Xerox
    dev_broken = cupshelpers.Device(
        broken_uri,
        **{"device-info": "driverless",
           "device-id": "MFG:Broken Xerox;MDL:B235 MFP;CMD:PCLM;",
           "device-make-and-model": "Broken Xerox B235 MFP"}
    )
    dev_broken.driverless = True

    # Simulate device selection change in treeview
    device_model = MagicMock()
    device_model.get_iter.return_value = "iter-broken"
    device_model.get_value.return_value = dev_broken
    np.tvNPDeviceURIs = MagicMock()
    np.tvNPDeviceURIs.get_model.return_value = device_model
    np.tvNPDeviceURIs.get_cursor.return_value = (0, None)
    np.lblNPDeviceDescription = MagicMock()
    np.new_printer_device_tabs = {}
    np.ntbkNPType = MagicMock()
    np.entNPTDevice = MagicMock()
    np.entNPLocation = MagicMock()
    np._host = "localhost"
    np.setNPButtons = MagicMock()
    newprinter.NewPrinterGUI.on_tvNPDeviceURIs_cursor_changed(np, np.tvNPDeviceURIs)

    assert np.device is dev_broken
    assert np._cached_driverless_ppd is None

    makes_model_broken = Gtk.ListStore(str, str)
    np.tvNPMakes.get_model.return_value = makes_model_broken
    np.tvNPMakes.get_cursor.return_value = (None, None)
    newprinter.NewPrinterGUI._installPrinterFromDeviceID(np, dev_broken.id, np.PAGE_SELECT_DEVICE, 1)
    assert dev_broken._driverless_failed is True
    assert np.auto_make == "Broken Xerox"

    make_rows_broken = [row[0] for row in makes_model_broken]

    # No Broken make row, nothing recommended, lands on Generic (row 0)
    assert not any("Broken" in r for r in make_rows_broken)
    assert not any("(recommended)" in r for r in make_rows_broken)
    cursor_calls = np.tvNPMakes.set_cursor.call_args_list
    assert cursor_calls
    last_path = cursor_calls[-1][0][0]
    iter_at_cursor = makes_model_broken.get_iter(last_path)
    assert makes_model_broken.get_value(iter_at_cursor, 1) == "Generic"


def test_selection_order_broken_xerox_then_xerox_via_back():
    """Verify selecting Broken Xerox, clicking Back, and selecting Xerox works correctly."""
    np = get_dummy_gui()
    xerox_uri = "ipp://xerox.local/"
    broken_uri = "ipps://broken-xerox.local/"
    xerox_ppd = f"driverless:{xerox_uri}"
    broken_ppd = f"driverless:{broken_uri}"

    ppds_dict = {
        "foomatic:Generic-PostScript.ppd": {
            "ppd-make": ["Generic"],
            "ppd-make-and-model": ["Generic PostScript Printer"],
            "ppd-device-id": [""],
            "ppd-type": ["postscript"],
            "ppd-natural-language": ["en"],
        },
        "foomatic:Xerox-Phaser_3020.ppd": {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox Phaser 3020"],
            "ppd-device-id": [""],
            "ppd-type": ["postscript"],
            "ppd-natural-language": ["en"],
        },
        xerox_ppd: {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox B235 MFP, driverless, cups-filters 2.0.0"],
            "ppd-device-id": ["MFG:Xerox;MDL:B235 MFP;CMD:PCLM;"],
            "ppd-type": ["pdf"],
            "ppd-natural-language": ["en"],
        },
        broken_ppd: {
            "ppd-make": ["Broken Xerox"],
            "ppd-make-and-model": ["Broken Xerox B235 MFP, driverless, cups-filters 2.0.0"],
            "ppd-device-id": ["MFG:Broken Xerox;MDL:B235 MFP;CMD:PCLM;"],
            "ppd-type": ["pdf"],
            "ppd-natural-language": ["en"],
        },
    }
    np.ppds = cupshelpers.ppds.PPDs(ppds_dict)
    np.driverless_ppds = {
        xerox_ppd: ppds_dict[xerox_ppd],
        broken_ppd: ppds_dict[broken_ppd],
    }

    mock_xerox_ppd = MagicMock(spec=cups.PPD)
    def mock_find_attr(name):
        attr = MagicMock()
        if name in ("NickName", "ModelName"):
            attr.value = "Xerox B235 MFP, driverless, cups-filters 2.0.0"
            return attr
        elif name == "Manufacturer":
            attr.value = "Xerox"
            return attr
        return None
    mock_xerox_ppd.findAttr.side_effect = mock_find_attr

    def mock_validate(name):
        if name == xerox_ppd:
            return mock_xerox_ppd
        return None
    np._validateDriverlessPPD = MagicMock(side_effect=mock_validate)
    np.fillDriverList = MagicMock()
    np.entNPDownloadableDriverSearch = MagicMock()
    np.searchedfordriverpackages = False
    np.installed_driver_files = []

    # 1. Select Broken Xerox first
    dev_broken = cupshelpers.Device(
        broken_uri,
        **{"device-info": "driverless",
           "device-id": "MFG:Broken Xerox;MDL:B235 MFP;CMD:PCLM;",
           "device-make-and-model": "Broken Xerox B235 MFP"}
    )
    dev_broken.driverless = True
    np.device = dev_broken

    makes_model_broken = Gtk.ListStore(str, str)
    np.tvNPMakes = MagicMock()
    np.tvNPMakes.get_model.return_value = makes_model_broken
    np.tvNPMakes.get_cursor.return_value = (None, None)

    newprinter.NewPrinterGUI._installPrinterFromDeviceID(np, dev_broken.id, np.PAGE_SELECT_DEVICE, 1)
    assert dev_broken._driverless_failed is True
    assert np.auto_make == "Broken Xerox"

    make_rows_broken = [row[0] for row in makes_model_broken]
    assert not any("Broken" in r for r in make_rows_broken)
    assert not any("(recommended)" in r for r in make_rows_broken)
    cursor_calls = np.tvNPMakes.set_cursor.call_args_list
    assert cursor_calls
    last_path = cursor_calls[-1][0][0]
    iter_at_cursor = makes_model_broken.get_iter(last_path)
    assert makes_model_broken.get_value(iter_at_cursor, 1) == "Generic"

    # 2. Simulate Back button to device selection page
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = np.PAGE_SELECT_INSTALL_METHOD
    np.nextNPTab = MagicMock()
    newprinter.NewPrinterGUI.on_btnNPBack_clicked(np, None)
    np.nextNPTab.assert_called_with(-1)

    # 3. Select normal Xerox
    dev_xerox = cupshelpers.Device(
        xerox_uri,
        **{"device-info": "driverless",
           "device-id": "MFG:Xerox;MDL:B235 MFP;CMD:PCLM;",
           "device-make-and-model": "Xerox B235 MFP"}
    )
    dev_xerox.driverless = True

    device_model = MagicMock()
    device_model.get_iter.return_value = "iter-xerox"
    device_model.get_value.return_value = dev_xerox
    np.tvNPDeviceURIs = MagicMock()
    np.tvNPDeviceURIs.get_model.return_value = device_model
    np.tvNPDeviceURIs.get_cursor.return_value = (0, None)
    np.lblNPDeviceDescription = MagicMock()
    np.new_printer_device_tabs = {}
    np.ntbkNPType = MagicMock()
    np.entNPTDevice = MagicMock()
    np.entNPLocation = MagicMock()
    np._host = "localhost"
    np.setNPButtons = MagicMock()
    newprinter.NewPrinterGUI.on_tvNPDeviceURIs_cursor_changed(np, np.tvNPDeviceURIs)

    assert np.device is dev_xerox
    assert np._cached_driverless_ppd is None

    makes_model_xerox = Gtk.ListStore(str, str)
    np.tvNPMakes.get_model.return_value = makes_model_xerox
    np.tvNPMakes.get_cursor.return_value = (None, None)
    newprinter.NewPrinterGUI._installPrinterFromDeviceID(np, dev_xerox.id, np.PAGE_SELECT_DEVICE, 1)
    assert np.auto_driver == xerox_ppd
    assert np.auto_make == "Xerox"

    make_rows_xerox = [row[0] for row in makes_model_xerox]
    assert any("Xerox" in r and "recommended" in r for r in make_rows_xerox)



def test_cancel_then_add_resets_cancelled_and_populates_driver_list():
    """Verify that cancelling a search and opening Add again properly resets
    _cancelled and _op_abandoned, and populates the driver list for a Xerox printer."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    import newprinter
    np = newprinter.NewPrinterGUI()

    # 1. Start initial Add session
    np.init("printer")
    assert np._cancelled is False

    # 2. User cancels search
    np.on_NPCancel(None)
    assert np._cancelled is True

    # 3. User clicks Add again on the same reused instance
    np.init("printer")
    assert np._cancelled is False
    assert np._op_abandoned is False
    assert np._cached_driverless_ppd is None

    # Mock cups for the subsequent driverless PPD validation
    np.cups = MagicMock()
    np.cups.getServerPPD = MagicMock(return_value="/tmp/mock.ppd")

    # 4. Driverless Xerox printer detected
    xerox_uri = "ipps://Xerox(R)%20B235%20MFP._ipps._tcp.local/"
    xerox_ppd = f"driverless:{xerox_uri}"
    dev_xerox = cupshelpers.Device(
        xerox_uri,
        **{"device-class": "network",
           "device-info": "Xerox B235 MFP (driverless)",
           "device-id": "MANUFACTURER:Xerox;MODEL:B235 MFP;CMD:PCLM;",
           "device-make-and-model": "Xerox B235 MFP"}
    )
    dev_xerox.driverless = True
    np.device = dev_xerox

    ppds_dict = {
        "foomatic:Generic-PostScript.ppd": {
            "ppd-make": ["Generic"],
            "ppd-make-and-model": ["Generic PostScript Printer"],
            "ppd-device-id": [""],
        },
        xerox_ppd: {
            "ppd-make": ["Xerox"],
            "ppd-make-and-model": ["Xerox B235 MFP, driverless, cups-filters 2.0.0"],
            "ppd-device-id": ["MANUFACTURER:Xerox;MODEL:B235 MFP;CMD:PCLM;"],
        },
    }
    np.ppds = cupshelpers.ppds.PPDs(ppds_dict)
    np.driverless_ppds = {xerox_ppd: ppds_dict[xerox_ppd]}

    mock_ppd_obj = MagicMock(spec=cups.PPD)
    def mock_find_attr(name):
        attr = MagicMock()
        if name in ("NickName", "ModelName"):
            attr.value = "Xerox B235 MFP, driverless, cups-filters 2.0.0"
            return attr
        elif name == "Manufacturer":
            attr.value = "Xerox"
            return attr
        return None
    mock_ppd_obj.findAttr.side_effect = mock_find_attr

    with patch('cups.PPD', return_value=mock_ppd_obj), patch('os.unlink'):
        np._installPrinterFromDeviceID(np.device.id, np.PAGE_SELECT_DEVICE, 1)

        makes_model = np.tvNPMakes.get_model()
        rows = [row[0] for row in makes_model] if makes_model else []
        assert len(rows) > 0, "Makes list must not be empty after cancelling previous search"
        assert any("Xerox" in r for r in rows)


def test_repeated_cancel_then_add_lifecycle():
    """Verify that repeated Add -> Cancel cycles repeatedly reset _cancelled and _op_abandoned."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    import newprinter
    np = newprinter.NewPrinterGUI()

    for i in range(3):
        np.init("printer")
        assert np._cancelled is False
        assert np._op_abandoned is False
        np._op_abandoned = True
        np.on_NPCancel(None)
        assert np._cancelled is True
        assert np.device is None

    np.init("printer")
    assert np._cancelled is False
    assert np._op_abandoned is False


def test_cancel_during_forward_ppd_loading_unblocks_overlay():
    """Verify that cancelling while loading PPDs removes the overlay blocker,
    and a subsequent Add session is completely unblocked."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    import newprinter
    np = newprinter.NewPrinterGUI()

    # Session 1: Add
    np.init("printer")
    assert getattr(np, '_overlay_blocker', None) is None or np._overlay_blocker.get_parent() is None

    dev = cupshelpers.Device("ipps://Xerox-B235.local/", **{
        "device-class": "network",
        "device-info": "Xerox B235 MFP (driverless)",
        "device-make-and-model": "Xerox B235 MFP",
        "device-id": "MANUFACTURER:Xerox;MODEL:B235 MFP;"
    })
    dev.driverless = True
    np.device = dev

    # Forward clicked -> _loadPPDsForDevice runs
    with patch('ppdsloader.PPDsLoader.run'):
        np._loadPPDsForDevice(dev.id, dev.uri)

    # During load, wizard is busy and blocker is attached to overlay
    assert np.ppdsloader is not None
    assert getattr(np, '_overlay_blocker', None) is not None
    assert np._overlay_blocker.get_parent() is np._overlay

    # Immediately Cancel
    np.on_NPCancel(None)

    # After Cancel, ppdsloader is destroyed and blocker is detached
    assert np.ppdsloader is None
    assert np._overlay_blocker.get_parent() is None
    assert np._cancelled is True

    # Session 2: User opens Add Printer again
    np.init("printer")

    # In session 2, flags are reset and blocker remains detached
    assert np._cancelled is False
    assert np._op_abandoned is False
    assert getattr(np, '_overlay_blocker', None) is None or np._overlay_blocker.get_parent() is None


def test_back_during_forward_ppd_loading_unblocks_overlay():
    """Verify that clicking Back while loading PPDs removes the overlay blocker."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    import newprinter
    np = newprinter.NewPrinterGUI()

    np.init("printer")
    dev = cupshelpers.Device("ipps://Xerox-B235.local/", **{
        "device-class": "network",
        "device-info": "Xerox B235 MFP (driverless)",
        "device-id": "MANUFACTURER:Xerox;MODEL:B235 MFP;"
    })
    np.device = dev

    with patch('ppdsloader.PPDsLoader.run'):
        np._loadPPDsForDevice(dev.id, dev.uri)

    assert np.ppdsloader is not None
    assert getattr(np, '_overlay_blocker', None) is not None
    assert np._overlay_blocker.get_parent() is np._overlay

    # User clicks Back
    np.on_btnNPBack_clicked(np.btnNPBack)

    assert np.ppdsloader is None
    assert np._overlay_blocker.get_parent() is None


def test_async_discovery_groups_legacy_usb_when_ipp_usb_has_usb_ser():
    """Verify that a legacy USB printer discovered in batch 1 groups
    when its IPP-over-USB counterpart arrives in batch 2 with matching usb_SER."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    from unittest.mock import MagicMock
    import newprinter
    import cupshelpers
    import dnssdresolve

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    # Batch 1: CUPS discovers legacy USB device
    usb_dev = cupshelpers.Device(
        'usb://Xerox/B235%20MFP?serial=34004H030206H&interface=1',
        **{'device-class': 'direct',
           'device-info': 'Xerox B235 MFP',
           'device-make-and-model': 'Xerox B235 MFP',
           'device-id': 'MANUFACTURER:Xerox;MODEL:B235 MFP;SN:34004H030206H;'})
    gui.add_devices({usb_dev.uri: usb_dev}, None, no_more=False)

    # Legacy USB is present after batch 1
    phys_usb = [p for p in gui.devices if p.devices[0].uri == usb_dev.uri]
    assert len(phys_usb) == 1

    # Batch 2: DNS-SD resolves IPP-over-USB device with usb_SER
    ipp_dev = cupshelpers.Device(
        'ipp://Xerox(R)%20B235%20MFP%20(USB)._ipp._tcp.local/',
        **{'device-class': 'network',
           'device-info': 'Xerox(R) B235 MFP (USB)',
           'device-make-and-model': 'Xerox(R) B235 MFP (USB)',
           'device-id': 'CMD:AppleRaster,URF,PWGRaster,PWG,PCLM,JPEG,PS,TEXT;'})
    ipp_dev.address = '127.0.0.1'

    # Simulate DNS-SD resolver reply setting usb_SER
    resolver = dnssdresolve.DNSSDHostNamesResolver.__new__(dnssdresolve.DNSSDHostNamesResolver)
    resolver._devices = {ipp_dev.uri: ipp_dev}
    service = dnssdresolve._service_tuple_from_uri(ipp_dev.uri)
    resolver._device_uri_by_name = {service: ipp_dev.uri}
    resolver._unresolved = 1
    resolver._reply_handler = lambda devices: None
    resolver._reply('iface', 'proto', 'Xerox(R) B235 MFP (USB)', '_ipp._tcp', 'local',
                    'ayushcod3r.local', 0, '127.0.0.1', 60000,
                    ['usb_SER=34004H030206H', 'usb_HWID=0924&9d3b'], 0)

    gui.add_devices({ipp_dev.uri: ipp_dev}, None, no_more=True)

    # Legacy USB and IPP-over-USB merge into one PhysicalDevice with both connections
    real_devices = [p for p in gui.devices if p.devices[0].uri]
    assert len(real_devices) == 1
    assert len(real_devices[0].devices) == 2
    assert real_devices[0].devices[0].uri == ipp_dev.uri
    assert real_devices[0].get_info() == 'Xerox B235 MFP'

    model = gui.tvNPDevices.get_model()
    row_names = []
    def scan(it):
        while it:
            row_names.append(model.get_value(it, 0) or '')
            child = model.iter_children(it)
            if child:
                scan(child)
            it = model.iter_next(it)
    scan(model.get_iter_first())

    assert any('Xerox B235 MFP' in name for name in row_names)


def test_async_discovery_groups_legacy_usb_wsl_loopback(monkeypatch):
    """Verify that a legacy USB printer groups with IPP-over-USB when resolved
    on a loopback interface ('lo') with non-127 address like WSL2."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    import socket
    from unittest.mock import MagicMock
    import newprinter
    import cupshelpers
    import dnssdresolve

    monkeypatch.setattr(socket, "if_indextoname", lambda idx: "lo" if idx == 1 else "eth0")

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    # Batch 1: Legacy USB device
    usb_dev = cupshelpers.Device(
        'usb://Xerox/B235%20MFP?serial=34004H030206H&interface=1',
        **{'device-class': 'direct',
           'device-info': 'Xerox B235 MFP',
           'device-make-and-model': 'Xerox B235 MFP',
           'device-id': 'MANUFACTURER:Xerox;MODEL:B235 MFP;SN:34004H030206H;'})
    gui.add_devices({usb_dev.uri: usb_dev}, None, no_more=False)

    # Batch 2: DNS-SD resolves on 10.255.255.254 with usb_SER
    ipp_dev = cupshelpers.Device(
        'ipp://Xerox(R)%20B235%20MFP%20(USB)._ipp._tcp.local/',
        **{'device-class': 'network',
           'device-info': 'Xerox(R) B235 MFP (USB)',
           'device-make-and-model': 'Xerox(R) B235 MFP (USB)',
           'device-id': 'CMD:AppleRaster,URF,PWGRaster,PWG,PCLM,JPEG,PS,TEXT;'})

    resolver = dnssdresolve.DNSSDHostNamesResolver.__new__(dnssdresolve.DNSSDHostNamesResolver)
    resolver._devices = {ipp_dev.uri: ipp_dev}
    service = dnssdresolve._service_tuple_from_uri(ipp_dev.uri)
    resolver._device_uri_by_name = {service: ipp_dev.uri}
    resolver._unresolved = 1
    resolver._reply_handler = lambda devices: None
    resolver._reply(1, 0, 'Xerox(R) B235 MFP (USB)', '_ipp._tcp', 'local',
                    'host.local', 0, '10.255.255.254', 60000,
                    ['usb_SER=34004H030206H'], 0)

    gui.add_devices({ipp_dev.uri: ipp_dev}, None, no_more=True)

    # Must be merged into 1 PhysicalDevice with 2 connections
    real_devices = [p for p in gui.devices if p.devices[0].uri]
    assert len(real_devices) == 1
    assert len(real_devices[0].devices) == 2
    assert real_devices[0].devices[0].uri == ipp_dev.uri

    # Verify GUI TreeView
    model = gui.tvNPDevices.get_model()
    target_iter = None
    it = model.get_iter_first()
    while it:
        if model.get_value(it, 1) == real_devices[0]:
            target_iter = it
            break
        it = model.iter_next(it)
    assert target_iter is not None

    path = model.get_path(target_iter)
    gui.tvNPDevices.set_cursor(path, gui.tvNPDevices.get_column(0), False)
    gui.on_tvNPDevices_cursor_changed(gui.tvNPDevices)

    uri_model = gui.tvNPDeviceURIs.get_model()
    conn_entries = [uri_model.get_value(uri_model.get_iter(Gtk.TreePath(i)), 0)
                    for i in range(len(uri_model))]
    assert conn_entries == ["IPP over USB", "USB"]
    assert gui.device.uri == ipp_dev.uri


def test_btnNPCancel_loaded_in_getWidgets():
    """Verify that btnNPCancel is properly bound as a widget when NewPrinterGUI initializes."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    import newprinter
    np = newprinter.NewPrinterGUI()
    assert hasattr(np, "btnNPCancel")
    assert isinstance(np.btnNPCancel, Gtk.Button)


def test_cancel_button_sensitivity_during_search_and_noncancelable_operations():
    """Verify Cancel button is enabled during search operations, disabled during
    non-cancelable operations, and re-enabled when the wizard returns to idle."""
    np = get_dummy_gui()
    np._overlay = Gtk.Overlay()
    np.ntbkNewPrinter = Gtk.Notebook()
    np._overlay.add(np.ntbkNewPrinter)
    np._overlay_vbox = Gtk.Box()
    np._overlay_spinner = MagicMock()
    np._overlay_label = MagicMock()
    np.btnNPForward = Gtk.Button()
    np.btnNPApply = Gtk.Button()
    np.btnNPCancel = Gtk.Button()
    np.btnNPBack = Gtk.Button()
    np.setNPButtons = MagicMock()

    # 1. Search operation: Cancel button remains enabled
    newprinter.NewPrinterGUI._set_wizard_busy(np, True, "Searching for drivers", cancelable=True)
    assert np.btnNPCancel.get_sensitive() is True
    assert np.btnNPForward.get_sensitive() is False
    assert np.btnNPApply.get_sensitive() is False

    # 2. Return to idle: Cancel button is enabled
    newprinter.NewPrinterGUI._set_wizard_busy(np, False)
    assert np.btnNPCancel.get_sensitive() is True

    # 3. Non-cancelable operation: Cancel button is disabled/greyed out
    newprinter.NewPrinterGUI._set_wizard_busy(np, True, "Applying changes", cancelable=False)
    assert np.btnNPCancel.get_sensitive() is False
    assert np.btnNPForward.get_sensitive() is False
    assert np.btnNPApply.get_sensitive() is False

    # 4. Return to idle: Cancel button is re-enabled
    newprinter.NewPrinterGUI._set_wizard_busy(np, False)
    assert np.btnNPCancel.get_sensitive() is True


def test_run_blocking_cancel_button_state_for_search_and_apply():
    """Verify _run_blocking keeps Cancel enabled for search operations (e.g. getServerPPD)
    and disables Cancel during non-cancelable operations (e.g. addPrinter)."""
    np = get_dummy_gui()
    np._overlay = Gtk.Overlay()
    np.ntbkNewPrinter = Gtk.Notebook()
    np._overlay.add(np.ntbkNewPrinter)
    np._overlay_vbox = Gtk.Box()
    np._overlay_spinner = MagicMock()
    np._overlay_label = MagicMock()
    np.btnNPForward = Gtk.Button()
    np.btnNPApply = Gtk.Button()
    np.btnNPCancel = Gtk.Button()
    np.btnNPBack = Gtk.Button()
    np.setNPButtons = MagicMock()

    # Mock cups connection that runs operation on worker and allows checking sensitivity during op
    observed_sensitivity = []

    def mock_search_op():
        observed_sensitivity.append(np.btnNPCancel.get_sensitive())
        return "ppd_content"

    def mock_apply_op():
        observed_sensitivity.append(np.btnNPCancel.get_sensitive())
        return None

    # Search op (e.g., getServerPPD): Cancel button must be sensitive during execution
    observed_sensitivity.clear()
    np.cups.getServerPPD = mock_search_op
    np._run_blocking(np.cups.getServerPPD, spinner_text="Searching for drivers")
    assert observed_sensitivity == [True]
    assert np.btnNPCancel.get_sensitive() is True

    # Apply op (e.g., addPrinter): Cancel button must be insensitive during execution
    observed_sensitivity.clear()
    np.cups.addPrinter = mock_apply_op
    np._run_blocking(np.cups.addPrinter, spinner_text="Applying changes")
    assert observed_sensitivity == [False]
    assert np.btnNPCancel.get_sensitive() is True


def test_cancel_button_disabled_during_apply_and_restored_on_error():
    """Verify that on_btnNPApply_clicked disables btnNPCancel, and restores it on error."""
    np = get_dummy_gui()
    np.dialog_mode = "printer"
    np.entNPName = MagicMock()
    np.entNPName.get_text.return_value = "TestPrinter"
    np.entNPLocation = MagicMock()
    np.entNPLocation.get_text.return_value = "Office"
    np.entNPDescription = MagicMock()
    np.entNPDescription.get_text.return_value = "LaserJet"
    np.isSharedCbx = MagicMock()
    np.isSharedCbx.get_active.return_value = False
    np.ppd = "foomatic:Generic.ppd"
    np.options = {}
    np.device = cupshelpers.Device("ipp://test.local/ipp/print")
    np.NewPrinterWindow = MagicMock()
    np.ntbkNewPrinter = MagicMock()
    np.btnNPForward = MagicMock()
    np.btnNPBack = MagicMock()
    np.btnNPApply = Gtk.Button()
    np.btnNPCancel = Gtk.Button()
    np._overlay = Gtk.Overlay()
    np._overlay_vbox = Gtk.Box()
    np._overlay_spinner = MagicMock()
    np._overlay_label = MagicMock()
    np.show_IPP_Error = MagicMock()

    cancel_sensitivity_history = []

    def mock_add_printer(*args, **kwargs):
        cancel_sensitivity_history.append(np.btnNPCancel.get_sensitive())
        raise cups.IPPError(cups.IPP_NOT_AUTHORIZED, "Not authorized")

    np.cups.addPrinter = mock_add_printer

    # Apply attempted and fails with IPPError
    np.on_btnNPApply_clicked(np.btnNPApply)

    # Cancel button was disabled during the operation
    assert False in cancel_sensitivity_history
    # After error handling and _set_wizard_busy(False), Cancel button is re-enabled
    assert np.btnNPCancel.get_sensitive() is True



def test_lpd_dnssd_and_lpd_gui_single_entry():
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    from unittest.mock import MagicMock
    import gi
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk
    import newprinter
    import cupshelpers

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    d1 = cupshelpers.Device(
        "dnssd://OpenPrinting%20LPD%20Printer._printer._tcp.local/?uuid=cbca9fde-d208-4156-9a2f-82857dd0be5f",
        **{"device-class": "network",
           "device-make-and-model": "OpenPrinting LPD Printer",
           "device-info": "OpenPrinting LPD"})
    d2 = cupshelpers.Device(
        "lpd://OpenPrinting%20LPD%20Printer._printer._tcp.local/",
        **{"device-class": "network",
           "device-make-and-model": "OpenPrinting LPD Printer",
           "device-info": "OpenPrinting LPD"})

    d3 = cupshelpers.Device(
        "dnssd://OpenPrinting%20AppSocket%20Printer._pdl-datastream._tcp.local/?uuid=cbca9fde-d208-4156-9a2f-82857dd0be5f",
        **{"device-class": "network",
           "device-make-and-model": "OpenPrinting AppSocket Printer",
           "device-info": "OpenPrinting AppSocket"})
    d4 = cupshelpers.Device(
        "socket://OpenPrinting%20AppSocket%20Printer._pdl-datastream._tcp.local/",
        **{"device-class": "network",
           "device-make-and-model": "OpenPrinting AppSocket Printer",
           "device-info": "OpenPrinting AppSocket"})

    d5 = cupshelpers.Device(
        "socket://Another%20AppSocket%20Printer._pdl-datastream._tcp.local/",
        **{"device-class": "network",
           "device-make-and-model": "Another AppSocket Printer",
           "device-info": "Another AppSocket"})

    d_legacy_lpd = cupshelpers.Device(
        "lpd://192.168.1.102/",
        **{"device-class": "network",
           "device-make-and-model": "Legacy IP LPD Printer",
           "device-info": "Legacy IP LPD"})

    d_legacy_socket = cupshelpers.Device(
        "socket://192.168.1.103:9100",
        **{"device-class": "network",
           "device-make-and-model": "Legacy IP Socket Printer",
           "device-info": "Legacy IP Socket"})

    devs = {d.uri: d for d in [d1, d2, d3, d4, d5, d_legacy_lpd, d_legacy_socket]}
    gui.add_devices(devs, None, no_more=True)

    model = gui.tvNPDevices.get_model()

    dnssd_iter = gui.devices_dnssd_iter
    child = model.iter_children(dnssd_iter)
    dnssd_items = []
    while child:
        dnssd_items.append(model.get_value(child, 0))
        child = model.iter_next(child)

    assert dnssd_items.count("OpenPrinting LPD") == 1
    assert dnssd_items.count("OpenPrinting AppSocket") == 1
    assert "Another AppSocket" in dnssd_items
    assert len(dnssd_items) == 3

    legacy_iter = gui.devices_legacy_iter
    child = model.iter_children(legacy_iter)
    legacy_items = []
    while child:
        legacy_items.append(model.get_value(child, 0))
        child = model.iter_next(child)

    assert any("Legacy IP LPD" in item for item in legacy_items)
    assert any("Legacy IP Socket" in item for item in legacy_items)
    assert not any("OpenPrinting LPD" in item for item in legacy_items)
    assert not any("OpenPrinting AppSocket" in item for item in legacy_items)
    assert len(legacy_items) == 2


def test_kyocera_ipp_dnssd_and_ipps_gui_single_entry():
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    from unittest.mock import MagicMock
    import gi
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk
    import newprinter
    import cupshelpers

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    d_ipps = cupshelpers.Device(
        "ipps://Kyocera%20ECOSYS%20M2040dn._ipps._tcp.local/",
        **{"device-class": "network",
           "device-make-and-model": "Kyocera ECOSYS M2040dn (KPDL) (driverless)",
           "device-info": "Kyocera ECOSYS M2040dn"})

    d_dnssd = cupshelpers.Device(
        "dnssd://Kyocera%20ECOSYS%20M2040dn._ipp._tcp.local/?uuid=4509a320-00a0-008f-00b6-002507510eca",
        **{"device-class": "network",
           "device-make-and-model": "Kyocera ECOSYS M2040dn",
           "device-info": "Kyocera ECOSYS M2040dn"})
    d_dnssd.hostname = "KM7B6A91"
    d_dnssd.address = "192.168.1.102"

    d_ip = cupshelpers.Device(
        "socket://192.168.1.102",
        **{"device-class": "network",
           "device-make-and-model": "Kyocera ECOSYS M2040dn",
           "device-info": "Kyocera ECOSYS M2040dn"})

    devs = {d.uri: d for d in [d_ipps, d_dnssd, d_ip]}
    gui.add_devices(devs, None, no_more=True)

    model = gui.tvNPDevices.get_model()

    dnssd_iter = gui.devices_dnssd_iter
    child = model.iter_children(dnssd_iter)
    dnssd_items = []
    phys_devs = []
    while child:
        dnssd_items.append(model.get_value(child, 0))
        phys_devs.append(model.get_value(child, 1))
        child = model.iter_next(child)

    assert dnssd_items.count("Kyocera ECOSYS M2040dn") == 1
    assert len(phys_devs) == 1
    conn_devs = phys_devs[0].get_devices()
    assert len(conn_devs) == 2
    uris = [d.uri for d in conn_devs]
    assert "ipp://Kyocera%20ECOSYS%20M2040dn._ipp._tcp.local/" in uris
    assert "ipps://Kyocera%20ECOSYS%20M2040dn._ipps._tcp.local/" in uris

    legacy_iter = gui.devices_legacy_iter
    child = model.iter_children(legacy_iter)
    legacy_items = []
    legacy_phys_devs = []
    while child:
        legacy_items.append(model.get_value(child, 0))
        legacy_phys_devs.append(model.get_value(child, 1))
        child = model.iter_next(child)

    assert any("Kyocera ECOSYS M2040dn" in item for item in legacy_items)
    assert len(legacy_phys_devs) == 1
    assert legacy_phys_devs[0].is_literal_ip() is True

    child_entry = model.iter_children(dnssd_iter)
    path = model.get_path(child_entry)
    gui.tvNPDevices.get_cursor = MagicMock(return_value=(path, None))
    gui.on_tvNPDevices_cursor_changed(gui.tvNPDevices)

    uri_model = gui.tvNPDeviceURIs.get_model()
    it = uri_model.get_iter_first()
    conn_labels = []
    while it:
        conn_labels.append(uri_model.get_value(it, 0))
        it = uri_model.iter_next(it)

    assert conn_labels == [
        "IPP with TLS security (recommended)",
        "IPP"
    ]
    assert gui.device.uri == d_ipps.uri


def test_printer_url_display_unquoted_and_socket_consistency():
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    from unittest.mock import MagicMock
    import gi
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk
    import newprinter
    import cupshelpers

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    d_ipps = cupshelpers.Device(
        "ipps://Xerox(R)%20B235%20MFP._ipps._tcp.local/",
        **{"device-class": "network",
           "device-make-and-model": "Xerox B235 MFP (driverless)",
           "device-info": "Xerox(R) B235 MFP"})

    d_socket = cupshelpers.Device(
        "socket://Kyocera%20ECOSYS%20M2040dn._pdl-datastream._tcp.local/",
        **{"device-class": "network",
           "device-make-and-model": "Kyocera ECOSYS M2040dn",
           "device-info": "Kyocera ECOSYS M2040dn"})

    devs = {d_ipps.uri: d_ipps, d_socket.uri: d_socket}
    gui.add_devices(devs, None, no_more=True)

    model = gui.tvNPDevices.get_model()
    dnssd_iter = gui.devices_dnssd_iter

    xerox_path = None
    kyocera_path = None
    child = model.iter_children(dnssd_iter)
    while child:
        name = model.get_value(child, 0)
        if "Xerox" in name:
            xerox_path = model.get_path(child)
        elif "Kyocera" in name:
            kyocera_path = model.get_path(child)
        child = model.iter_next(child)

    assert xerox_path is not None
    assert kyocera_path is not None

    gui.tvNPDevices.get_cursor = MagicMock(return_value=(xerox_path, None))
    gui.on_tvNPDevices_cursor_changed(gui.tvNPDevices)
    assert gui.ntbkNPType.get_current_page() == 0
    assert gui.lblNPDeviceDescription.get_text() == "ipps://Xerox(R) B235 MFP._ipps._tcp.local/"
    assert gui.device.uri == "ipps://Xerox(R)%20B235%20MFP._ipps._tcp.local/"

    gui.tvNPDevices.get_cursor = MagicMock(return_value=(kyocera_path, None))
    gui.on_tvNPDevices_cursor_changed(gui.tvNPDevices)
    assert gui.ntbkNPType.get_current_page() == 0
    assert gui.lblNPDeviceDescription.get_text() == "socket://Kyocera ECOSYS M2040dn._pdl-datastream._tcp.local/"
    assert gui.device.uri == "socket://Kyocera%20ECOSYS%20M2040dn._pdl-datastream._tcp.local/"
    assert gui.getDeviceURI() == "socket://Kyocera%20ECOSYS%20M2040dn._pdl-datastream._tcp.local/"


def _make_sample_usb_devices():
    dev_usb = cupshelpers.Device(
        "usb://Xerox/B235?serial=XYZ123",
        **{'device-info': 'Xerox B235 MFP', 'device-class': 'direct'})
    dev_usb.type = "usb"
    dev_usb.address = ''

    dev_ipp_usb = cupshelpers.Device(
        "ipp://Xerox%20B235._ipp._tcp.local/",
        **{'device-info': 'ipp-usb (driverless)', 'device-class': 'network'})
    dev_ipp_usb.type = "ipp"
    dev_ipp_usb.address = '127.0.0.1'

    return dev_usb, dev_ipp_usb


def _setup_physicaldevice_gui(devices):
    np = get_dummy_gui()
    np.device_selected = 0
    np.tvNPDeviceURIs = MagicMock()
    np.expNPDeviceURIs = MagicMock()
    np.lblNPDeviceDescription = MagicMock()
    np.ntbkNPType = MagicMock()
    np.new_printer_device_tabs = {}
    np.PAGE_SELECT_DEVICE = 1
    np.PAGE_DESCRIBE_PRINTER = 2

    mock_widget = MagicMock()
    mock_widget.get_cursor.return_value = ("0", 0)
    mock_model = MagicMock()
    mock_widget.get_model.return_value = mock_model
    mock_model.get_iter.return_value = "iter"

    mock_physicaldevice = MagicMock()
    mock_model.get_value.return_value = mock_physicaldevice
    mock_physicaldevice.get_devices.return_value = devices

    captured_models = []
    np.tvNPDeviceURIs.set_model.side_effect = captured_models.append

    return np, mock_widget, captured_models


def _setup_uri_selection_gui(monkeypatch, dialog_response=Gtk.ResponseType.YES):
    np = get_dummy_gui()
    del np.getDeviceURI  # Use real getDeviceURI implementation
    np.tvNPDeviceURIs = MagicMock()
    np.NewPrinterWindow = MagicMock()
    np.lblNPDeviceDescription = MagicMock()
    np.ntbkNPType = MagicMock()
    np.ntbkNewPrinter = MagicMock()
    np.new_printer_device_tabs = {"usb": 0, "ipp": 0}
    np.PAGE_SELECT_DEVICE = 1
    np.PAGE_DESCRIBE_PRINTER = 0
    np.entNPTDevice = MagicMock()
    np.entNPLocation = MagicMock()
    np._host = "localhost"
    np.setNPButtons = MagicMock()

    dialog_responses = []

    def mock_MessageDialog(*args, **kwargs):
        dialog = MagicMock()
        dialog.run = lambda: (dialog_responses.append(dialog_response) or dialog_response)
        dialog.destroy = MagicMock()
        return dialog

    monkeypatch.setattr(Gtk, "MessageDialog", mock_MessageDialog)

    dev_usb, dev_ipp_usb = _make_sample_usb_devices()

    model = Gtk.ListStore(str, object)
    model.append(("IPP over USB", dev_ipp_usb))
    model.append(("USB", dev_usb))

    np.tvNPDeviceURIs.get_model.return_value = model
    mock_column = MagicMock()
    np.tvNPDeviceURIs.get_column.return_value = mock_column

    np._physicaldevice_has_both_connections = True
    np.device = dev_ipp_usb

    return np, dev_usb, dev_ipp_usb, model, mock_column, dialog_responses


def test_connection_order_ipp_over_usb_first():
    """Verify that IPP-over-USB connections appear before legacy USB regardless of discovery order."""
    dev_usb, dev_ipp_usb = _make_sample_usb_devices()

    for devices in ([dev_usb, dev_ipp_usb], [dev_ipp_usb, dev_usb]):
        np, mock_widget, captured_models = _setup_physicaldevice_gui(devices)
        np.on_tvNPDevices_cursor_changed(mock_widget)

        assert len(captured_models) == 1
        items = [r[0] for r in captured_models[0]]
        assert "IPP over USB" in items[0], f"Expected 'IPP over USB' first, got: {items}"
        assert "USB" in items[1], f"Expected 'USB' second, got: {items}"


def test_connection_default_selection_ipp_over_usb():
    """Verify that IPP-over-USB is selected by default when both connections exist."""
    dev_usb, dev_ipp_usb = _make_sample_usb_devices()
    np, mock_widget, _ = _setup_physicaldevice_gui([dev_usb, dev_ipp_usb])

    np.on_tvNPDevices_cursor_changed(mock_widget)

    np.tvNPDeviceURIs.set_cursor.assert_called()
    call_args = np.tvNPDeviceURIs.set_cursor.call_args
    path_arg = call_args[0][0]
    assert str(path_arg) == "0" or path_arg == Gtk.TreePath(0)


def test_usb_only_printer_no_warning():
    """Verify USB-only printer works without warning and shows USB connection."""
    dev_usb, _ = _make_sample_usb_devices()
    np, mock_widget, captured_models = _setup_physicaldevice_gui([dev_usb])

    np.on_tvNPDevices_cursor_changed(mock_widget)

    assert len(captured_models) == 1
    items = [r[0] for r in captured_models[0]]
    assert len(items) == 1
    assert "USB" in items[0]
    assert getattr(np, '_physicaldevice_has_both_connections', False) is False


def test_ipp_over_usb_only_printer_no_warning():
    """Verify IPP-over-USB-only printer works without warning."""
    _, dev_ipp_usb = _make_sample_usb_devices()
    np, mock_widget, captured_models = _setup_physicaldevice_gui([dev_ipp_usb])

    np.on_tvNPDevices_cursor_changed(mock_widget)

    assert len(captured_models) == 1
    items = [r[0] for r in captured_models[0]]
    assert len(items) == 1
    assert "IPP over USB" in items[0]
    assert getattr(np, '_physicaldevice_has_both_connections', False) is False


def test_legacy_usb_selection_triggers_warning(monkeypatch):
    """Verify that selecting legacy USB while IPP-over-USB is available triggers warning and updates URI."""
    np, dev_usb, dev_ipp_usb, model, mock_column, dialog_responses = _setup_uri_selection_gui(
        monkeypatch, dialog_response=Gtk.ResponseType.YES)

    np.tvNPDeviceURIs.get_cursor.return_value = (Gtk.TreePath(1), mock_column)

    assert np.device == dev_ipp_usb
    assert np.device.uri == dev_ipp_usb.uri

    np.on_tvNPDeviceURIs_cursor_changed(np.tvNPDeviceURIs)

    assert len(dialog_responses) == 1
    assert dialog_responses[0] == Gtk.ResponseType.YES

    assert np.device == dev_usb
    assert np.device.uri == dev_usb.uri
    assert np.getDeviceURI() == dev_usb.uri


def test_legacy_usb_warning_cancel_restores_ipp_over_usb(monkeypatch):
    """Verify that cancelling the USB warning restores IPP-over-USB selection and prevents recursion."""
    np, dev_usb, dev_ipp_usb, model, mock_column, dialog_responses = _setup_uri_selection_gui(
        monkeypatch, dialog_response=Gtk.ResponseType.NO)

    np.tvNPDeviceURIs.get_cursor.return_value = (Gtk.TreePath(1), mock_column)

    cursor_calls = []

    def mock_set_cursor(path, column, expand):
        cursor_calls.append((path, column, expand))
        np.tvNPDeviceURIs.get_cursor.return_value = (path, column)
        np.on_tvNPDeviceURIs_cursor_changed(np.tvNPDeviceURIs)

    np.tvNPDeviceURIs.set_cursor = mock_set_cursor

    np.on_tvNPDeviceURIs_cursor_changed(np.tvNPDeviceURIs)

    assert len(dialog_responses) == 1
    assert dialog_responses[0] == Gtk.ResponseType.NO

    assert len(cursor_calls) >= 1
    assert str(cursor_calls[-1][0]) == "0" or cursor_calls[-1][0] == Gtk.TreePath(0)

    assert np.device == dev_ipp_usb
    assert np.device.uri == dev_ipp_usb.uri
    assert np.getDeviceURI() == dev_ipp_usb.uri


def test_add_devices_both_connections_survive_and_group():
    """Verify that when both legacy USB and IPP-over-USB are discovered, both survive
    suppression/filtering, group into a single PhysicalDevice, and display both connections."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk
    import newprinter
    import cupshelpers

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    dev_usb = cupshelpers.Device(
        'usb://Xerox/B235%20MFP?serial=34004H030206H&interface=1',
        **{'device-class': 'direct',
           'device-info': 'Xerox B235 MFP',
           'device-make-and-model': 'Xerox B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:34004H030206H;'})

    dev_ipp = cupshelpers.Device(
        'ipp://Xerox(R)%20B235%20MFP%20(USB)._ipp._tcp.local/',
        **{'device-class': 'network',
           'device-info': 'Xerox(R) B235 MFP (USB)',
           'device-make-and-model': 'Xerox(R) B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:34004H030206H;'})
    dev_ipp.address = '127.0.0.1'

    devices_dict = {dev_usb.uri: dev_usb, dev_ipp.uri: dev_ipp}
    gui.add_devices(devices_dict, None, no_more=True)

    xerox_phys = [p for p in gui.devices if p.sn == '34004H030206H']
    assert len(xerox_phys) == 1
    phys = xerox_phys[0]
    assert len(phys.get_devices()) == 2
    uris = [d.uri for d in phys.get_devices()]
    assert dev_usb.uri in uris
    assert dev_ipp.uri in uris

    model = gui.tvNPDevices.get_model()
    target_iter = None
    it = model.get_iter_first()
    while it:
        if model.get_value(it, 1) == phys:
            target_iter = it
            break
        it = model.iter_next(it)

    assert target_iter is not None
    path = model.get_path(target_iter)
    gui.tvNPDevices.set_cursor(path, gui.tvNPDevices.get_column(0), False)
    gui.on_tvNPDevices_cursor_changed(gui.tvNPDevices)

    uri_model = gui.tvNPDeviceURIs.get_model()
    assert uri_model is not None
    conn_entries = [uri_model.get_value(uri_model.get_iter(Gtk.TreePath(i)), 0)
                    for i in range(len(uri_model))]
    assert conn_entries == ["IPP over USB", "USB"]


def test_add_devices_batches_usb_then_ipp_over_usb():
    """Verify that if USB arrives in batch 1 and IPP-over-USB in batch 2, they merge."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk
    import newprinter
    import cupshelpers

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    dev_usb = cupshelpers.Device(
        'usb://Xerox/B235%20MFP?serial=34004H030206H&interface=1',
        **{'device-class': 'direct',
           'device-info': 'Xerox B235 MFP',
           'device-make-and-model': 'Xerox B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:34004H030206H;'})

    dev_ipp = cupshelpers.Device(
        'ipp://Xerox(R)%20B235%20MFP%20(USB)._ipp._tcp.local/',
        **{'device-class': 'network',
           'device-info': 'Xerox(R) B235 MFP (USB)',
           'device-make-and-model': 'Xerox(R) B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:34004H030206H;'})
    dev_ipp.address = '127.0.0.1'

    gui.add_devices({dev_usb.uri: dev_usb}, None, no_more=False)
    xerox_phys = [p for p in gui.devices if p.sn == '34004H030206H']
    assert len(xerox_phys) == 1
    assert len(xerox_phys[0].get_devices()) == 1

    gui.add_devices({dev_ipp.uri: dev_ipp}, None, no_more=True)
    xerox_phys = [p for p in gui.devices if p.sn == '34004H030206H']
    assert len(xerox_phys) == 1
    assert len(xerox_phys[0].get_devices()) == 2


def test_add_devices_batches_ipp_over_usb_then_usb():
    """Verify that if IPP-over-USB arrives in batch 1 and USB in batch 2, they merge."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk
    import newprinter
    import cupshelpers

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    dev_usb = cupshelpers.Device(
        'usb://Xerox/B235%20MFP?serial=34004H030206H&interface=1',
        **{'device-class': 'direct',
           'device-info': 'Xerox B235 MFP',
           'device-make-and-model': 'Xerox B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:34004H030206H;'})

    dev_ipp = cupshelpers.Device(
        'ipp://Xerox(R)%20B235%20MFP%20(USB)._ipp._tcp.local/',
        **{'device-class': 'network',
           'device-info': 'Xerox(R) B235 MFP (USB)',
           'device-make-and-model': 'Xerox(R) B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:34004H030206H;'})
    dev_ipp.address = '127.0.0.1'

    # Batch 1: IPP-over-USB device arrives
    gui.add_devices({dev_ipp.uri: dev_ipp}, None, no_more=False)
    xerox_phys = [p for p in gui.devices if p.sn == '34004H030206H']
    assert len(xerox_phys) == 1
    assert len(xerox_phys[0].get_devices()) == 1

    # Batch 2: USB device arrives
    gui.add_devices({dev_usb.uri: dev_usb}, None, no_more=True)
    xerox_phys = [p for p in gui.devices if p.sn == '34004H030206H']
    assert len(xerox_phys) == 1
    assert len(xerox_phys[0].get_devices()) == 2


def test_add_devices_duplicate_discovery_ignored():
    """Verify that receiving the same devices multiple times does not create duplicates."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk
    import newprinter
    import cupshelpers

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    dev_usb = cupshelpers.Device(
        'usb://Xerox/B235%20MFP?serial=34004H030206H&interface=1',
        **{'device-class': 'direct',
           'device-info': 'Xerox B235 MFP',
           'device-make-and-model': 'Xerox B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:34004H030206H;'})

    dev_ipp = cupshelpers.Device(
        'ipp://Xerox(R)%20B235%20MFP%20(USB)._ipp._tcp.local/',
        **{'device-class': 'network',
           'device-info': 'Xerox(R) B235 MFP (USB)',
           'device-make-and-model': 'Xerox(R) B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:34004H030206H;'})
    dev_ipp.address = '127.0.0.1'

    devices_dict = {dev_usb.uri: dev_usb, dev_ipp.uri: dev_ipp}
    gui.add_devices(devices_dict, None, no_more=False)
    # Second batch with same devices
    gui.add_devices(devices_dict, None, no_more=True)

    xerox_phys = [p for p in gui.devices if p.sn == '34004H030206H']
    assert len(xerox_phys) == 1
    assert len(xerox_phys[0].get_devices()) == 2


def test_add_devices_unrelated_printers_remain_separate():
    """Verify unrelated printers remain separate PhysicalDevices."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk
    import newprinter
    import cupshelpers

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    # USB printer
    dev_usb = cupshelpers.Device(
        'usb://Xerox/B235%20MFP?serial=SN_A&interface=1',
        **{'device-class': 'direct',
           'device-info': 'Xerox B235 MFP',
           'device-make-and-model': 'Xerox B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:SN_A;'})

    # Normal LAN IPP printer with the SAME serial SN_A
    dev_ipp_lan = cupshelpers.Device(
        'ipp://Xerox%20LAN._ipp._tcp.local/',
        **{'device-class': 'network',
           'device-info': 'Xerox B235 MFP (LAN)',
           'device-make-and-model': 'Xerox B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:SN_A;'})
    dev_ipp_lan.address = '192.168.1.100'

    # A second USB printer with different serial SN_B
    dev_usb_b = cupshelpers.Device(
        'usb://Xerox/B235%20MFP?serial=SN_B&interface=1',
        **{'device-class': 'direct',
           'device-info': 'Xerox B235 MFP B',
           'device-make-and-model': 'Xerox B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:SN_B;'})

    # A second IPP-over-USB printer with different serial SN_C
    dev_ipp_c = cupshelpers.Device(
        'ipp://Xerox%20C%20(USB)._ipp._tcp.local/',
        **{'device-class': 'network',
           'device-info': 'Xerox B235 MFP C',
           'device-make-and-model': 'Xerox B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:SN_C;'})
    dev_ipp_c.address = '127.0.0.1'

    all_devs = {d.uri: d for d in [dev_usb, dev_ipp_lan, dev_usb_b, dev_ipp_c]}
    gui.add_devices(all_devs, None, no_more=True)

    # Must produce 4 separate PhysicalDevices (excluding the '' manual placeholder)
    actual_printers = [p for p in gui.devices if p.firsturi != '']
    assert len(actual_printers) == 4


def test_add_devices_missing_serial_not_grouped():
    """Verify that USB and IPP-over-USB without serial numbers remain separate PhysicalDevices."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk
    import newprinter
    import cupshelpers

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    dev_usb_no_sn = cupshelpers.Device(
        'usb://Xerox/B235%20MFP?interface=1',
        **{'device-class': 'direct',
           'device-info': 'Xerox B235 MFP',
           'device-make-and-model': 'Xerox B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;'})

    dev_ipp_no_sn = cupshelpers.Device(
        'ipp://Xerox(R)%20B235%20MFP%20(USB)._ipp._tcp.local/',
        **{'device-class': 'network',
           'device-info': 'Xerox(R) B235 MFP (USB)',
           'device-make-and-model': 'Xerox(R) B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;'})
    dev_ipp_no_sn.address = '127.0.0.1'

    devices_dict = {dev_usb_no_sn.uri: dev_usb_no_sn, dev_ipp_no_sn.uri: dev_ipp_no_sn}
    gui.add_devices(devices_dict, None, no_more=True)

    # Without serial numbers, they must NOT be assumed to be the same printer
    actual_printers = [p for p in gui.devices if p.firsturi != '']
    assert len(actual_printers) == 2


def test_add_devices_usb_only_single_connection():
    """Verify that a USB-only printer creates 1 PhysicalDevice and shows USB connection."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk
    import newprinter
    import cupshelpers

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    dev_usb = cupshelpers.Device(
        'usb://Xerox/B235%20MFP?serial=34004H030206H&interface=1',
        **{'device-class': 'direct',
           'device-info': 'Xerox B235 MFP',
           'device-make-and-model': 'Xerox B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:34004H030206H;'})

    gui.add_devices({dev_usb.uri: dev_usb}, None, no_more=True)
    xerox_phys = [p for p in gui.devices if p.sn == '34004H030206H']
    assert len(xerox_phys) == 1
    assert len(xerox_phys[0].get_devices()) == 1

    model = gui.tvNPDevices.get_model()
    target_iter = None
    it = model.get_iter_first()
    while it:
        if model.get_value(it, 1) == xerox_phys[0]:
            target_iter = it
            break
        it = model.iter_next(it)

    assert target_iter is not None
    path = model.get_path(target_iter)
    gui.tvNPDevices.set_cursor(path, gui.tvNPDevices.get_column(0), False)
    gui.on_tvNPDevices_cursor_changed(gui.tvNPDevices)

    uri_model = gui.tvNPDeviceURIs.get_model()
    conn_entries = [uri_model.get_value(uri_model.get_iter(Gtk.TreePath(i)), 0)
                    for i in range(len(uri_model))]
    assert conn_entries == ["USB"]


def test_add_devices_ipp_over_usb_only_single_connection():
    """Verify that an IPP-over-USB-only printer creates 1 PhysicalDevice and shows IPP over USB connection."""
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk
    import newprinter
    import cupshelpers

    gui = newprinter.NewPrinterGUI()
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()

    dev_ipp = cupshelpers.Device(
        'ipp://Xerox(R)%20B235%20MFP%20(USB)._ipp._tcp.local/',
        **{'device-class': 'network',
           'device-info': 'Xerox(R) B235 MFP (USB)',
           'device-make-and-model': 'Xerox(R) B235 MFP',
           'device-id': 'MFG:Xerox;MDL:B235 MFP;SN:34004H030206H;'})
    dev_ipp.address = '127.0.0.1'

    gui.add_devices({dev_ipp.uri: dev_ipp}, None, no_more=True)
    xerox_phys = [p for p in gui.devices if p.sn == '34004H030206H']
    assert len(xerox_phys) == 1
    assert len(xerox_phys[0].get_devices()) == 1

    model = gui.tvNPDevices.get_model()
    target_iter = None
    it = model.get_iter_first()
    while it:
        if model.get_value(it, 1) == xerox_phys[0]:
            target_iter = it
            break
        it = model.iter_next(it)

    assert target_iter is not None
    path = model.get_path(target_iter)
    gui.tvNPDevices.set_cursor(path, gui.tvNPDevices.get_column(0), False)
    gui.on_tvNPDevices_cursor_changed(gui.tvNPDevices)

    uri_model = gui.tvNPDeviceURIs.get_model()
    conn_entries = [uri_model.get_value(uri_model.get_iter(Gtk.TreePath(i)), 0)
                    for i in range(len(uri_model))]
    assert conn_entries == ["IPP over USB"]


def test_ipp_usb_apply_legacy_usb_disables_ipp_usb(monkeypatch):
    """Verify that committing with Legacy USB requests disabled=True from ippusb."""
    import ippusb
    np, dev_usb, dev_ipp_usb, model, mock_column, _ = _setup_uri_selection_gui(
        monkeypatch, dialog_response=Gtk.ResponseType.YES)

    calls = []
    def mock_set_device_disabled(device_uri=None, disabled=True, **kwargs):
        calls.append((device_uri, disabled, kwargs))
        return True

    monkeypatch.setattr(ippusb, "set_device_disabled", mock_set_device_disabled)

    np.device = dev_usb
    np._physicaldevice_has_both_connections = True

    np._apply_ipp_usb_configuration()

    assert len(calls) == 1
    assert calls[0][0] == dev_usb.uri
    assert calls[0][1] is True


def test_ipp_usb_apply_ipp_over_usb_enables_ipp_usb(monkeypatch):
    """Verify that committing with IPP-over-USB requests disabled=False from ippusb."""
    import ippusb
    from PhysicalDevice import PhysicalDevice

    np, dev_usb, dev_ipp_usb, model, mock_column, _ = _setup_uri_selection_gui(
        monkeypatch, dialog_response=Gtk.ResponseType.YES)

    calls = []
    def mock_set_device_disabled(device_uri=None, disabled=False, **kwargs):
        calls.append((device_uri, disabled, kwargs))
        return True

    monkeypatch.setattr(ippusb, "set_device_disabled", mock_set_device_disabled)

    dev_ipp_usb.id_dict = {'SN': 'XYZ123'}
    phys = PhysicalDevice(dev_usb)
    phys.add_device(dev_ipp_usb)
    np.physicaldevice = phys
    np.device = dev_ipp_usb
    np._physicaldevice_has_both_connections = True

    np._apply_ipp_usb_configuration()

    assert len(calls) == 1
    assert calls[0][0] == dev_usb.uri
    assert calls[0][1] is False


def test_ipp_usb_api_unavailable_does_not_call_setconf(monkeypatch):
    """Verify that when the ipp-usb control API is unavailable, no setconf is attempted and no error is raised."""
    import ippusb
    np, dev_usb, dev_ipp_usb, model, mock_column, _ = _setup_uri_selection_gui(
        monkeypatch, dialog_response=Gtk.ResponseType.YES)

    monkeypatch.setattr(ippusb, "is_control_api_available", lambda **kwargs: False)

    setconf_called = []
    monkeypatch.setattr(ippusb, "_request", lambda *args, **kwargs: setconf_called.append(args))

    np.device = dev_usb
    np._physicaldevice_has_both_connections = True

    np._apply_ipp_usb_configuration()
    assert len(setconf_called) == 0


def test_on_btnNPApply_invokes_ipp_usb_configuration():
    """Verify that on_btnNPApply_clicked calls _apply_ipp_usb_configuration when adding a printer."""
    np = get_dummy_gui()
    np.dialog_mode = "printer"
    np.device = MagicMock()
    np.device.uri = "usb://HP/LaserJet"
    np.getDeviceURI = lambda: "usb://HP/LaserJet"
    np.ppd = "drv:///sample.drv/generic.ppd"
    np.options = {}
    np.entNPName = MagicMock()
    np.entNPName.get_text.return_value = "TestPrinter"
    np.entNPLocation = MagicMock()
    np.entNPLocation.get_text.return_value = ""
    np.entNPDescription = MagicMock()
    np.entNPDescription.get_text.return_value = ""
    np.isSharedCbx = MagicMock()
    np.isSharedCbx.get_active.return_value = False
    np.btnNPApply = MagicMock()
    np.cups = MagicMock()
    np._run_blocking = MagicMock()
    np.language = ["en_US"]
    np.emit = MagicMock()
    np.NewPrinterWindow = MagicMock()

    apply_calls = []
    np._apply_ipp_usb_configuration = lambda: apply_calls.append(True)

    np.on_btnNPApply_clicked(np.btnNPApply)

    assert len(apply_calls) == 1


def test_disabled_ipp_usb_printer_exposes_both_connections(monkeypatch):
    """Verify that a legacy USB printer with disabled ipp-usb exposes both IPP-over-USB and USB."""
    import ippusb
    import cupshelpers

    dev_usb = cupshelpers.Device(
        "usb://Xerox/B235%20MFP?serial=34004H030206H&interface=1",
        **{'device-info': 'Xerox B235 MFP', 'device-class': 'direct'})
    dev_usb.type = "usb"

    monkeypatch.setattr(ippusb, "get_disabled_device", lambda **kwargs: {
        "usb_MFG": "Xerox",
        "usb_MDL": "B235 MFP",
        "usb_SN": "34004H030206H",
        "disabled": True
    })

    np, mock_widget, captured_models = _setup_physicaldevice_gui([dev_usb])
    np.on_tvNPDevices_cursor_changed(mock_widget)

    assert len(captured_models) == 1
    model = captured_models[0]
    entries = [model.get_value(model.get_iter(Gtk.TreePath(i)), 0) for i in range(len(model))]
    assert entries == ["IPP over USB", "USB"]
    assert np._physicaldevice_has_both_connections is True

    placeholder = model.get_value(model.get_iter(Gtk.TreePath(0)), 1)
    assert getattr(placeholder, '_disabled_ipp_usb', False) is True
    assert getattr(placeholder, 'is_ipp_over_usb', False) is True
    assert placeholder._legacy_usb_device == dev_usb


def test_disabled_ipp_usb_printer_selecting_usb_warns(monkeypatch):
    """Verify that selecting legacy USB when printer was disabled still triggers warning."""
    import cupshelpers

    dev_usb = cupshelpers.Device(
        "usb://Xerox/B235?serial=XYZ123",
        **{'device-info': 'Xerox B235 MFP', 'device-class': 'direct'})
    dev_usb.type = "usb"

    placeholder = cupshelpers.Device("ipp://dummy._ipp._tcp.local/")
    placeholder.type = "ipp"
    placeholder.is_ipp_over_usb = True
    placeholder._disabled_ipp_usb = True
    placeholder._legacy_usb_device = dev_usb

    np, _, _, model, mock_column, dialog_responses = _setup_uri_selection_gui(
        monkeypatch, dialog_response=Gtk.ResponseType.YES)

    model.clear()
    model.append(("IPP over USB", placeholder))
    model.append(("USB", dev_usb))

    np.device = placeholder
    np._physicaldevice_has_both_connections = True

    np.tvNPDeviceURIs.get_cursor.return_value = (Gtk.TreePath(1), mock_column)
    np.on_tvNPDeviceURIs_cursor_changed(np.tvNPDeviceURIs)

    assert len(dialog_responses) == 1
    assert dialog_responses[0] == Gtk.ResponseType.YES
    assert np.device == dev_usb


def test_forward_on_disabled_ipp_usb_enables_and_resolves_real_device(monkeypatch):
    """Verify that advancing on a disabled IPP-over-USB placeholder re-enables and swaps device."""
    import cupshelpers

    np = get_dummy_gui()
    np.dialog_mode = "printer"
    np.PAGE_SELECT_DEVICE = 1
    np.PAGE_SELECT_INSTALL_METHOD = 2
    np.PAGE_DOWNLOAD_DRIVER = 3
    np.PAGE_CHOOSE_DRIVER_FROM_DB = 4
    np.ppds = None
    np.devid = None
    np.remotecupsqueue = None
    np._host = "localhost"
    np._encryption = None
    np.NewPrinterWindow = MagicMock()
    np.ntbkNewPrinter = MagicMock()
    np.ntbkNewPrinter.get_current_page.return_value = np.PAGE_SELECT_DEVICE

    dev_usb = cupshelpers.Device("usb://Xerox/B235?serial=XYZ123")
    dev_usb.type = "usb"
    dev_usb.id = "MFG:Xerox;MDL:B235;"

    placeholder = cupshelpers.Device("ipp://placeholder._ipp._tcp.local/")
    placeholder.type = "ipp"
    placeholder.is_ipp_over_usb = True
    placeholder._disabled_ipp_usb = True
    placeholder._legacy_usb_device = dev_usb
    placeholder.id_dict = {'SN': 'XYZ123'}

    real_ipp_dev = cupshelpers.Device("ipp://Xerox%20B235._ipp._tcp.local/")
    real_ipp_dev.type = "ipp"
    real_ipp_dev.id = "MFG:Xerox;MDL:B235;"
    real_ipp_dev.is_ipp_over_usb = True

    np.device = placeholder
    np.physicaldevice = MagicMock()
    np.physicaldevice.sn = "XYZ123"
    np.physicaldevice.devices = [dev_usb]

    enable_calls = []
    def mock_enable():
        enable_calls.append(True)
        return real_ipp_dev

    monkeypatch.setattr(np, "_enable_and_resolve_disabled_ipp_usb_device", mock_enable)
    load_ppd_calls = []
    monkeypatch.setattr(np, "_loadPPDsForDevice", lambda devid, uri: load_ppd_calls.append((devid, uri)))
    monkeypatch.setattr(np, "_selectDeviceForInstallation", lambda uri: None)

    res = np._handlePrinterInstallationStage(np.PAGE_SELECT_DEVICE, 1)

    assert len(enable_calls) == 1
    assert np.device == real_ipp_dev
    assert len(load_ppd_calls) == 1
    assert load_ppd_calls[0][1] == real_ipp_dev.uri


def test_active_ipp_usb_device_without_cups_usb_exposes_both_connections(monkeypatch):
    """Verify that when CUPS only sees IPP-over-USB (e.g., Kyocera ECOSYS M2040dn),
    consulting ippusb POST /get/devices still exposes both IPP over USB (default) and USB."""
    import ippusb
    import cupshelpers

    dev_ipp_usb = cupshelpers.Device(
        "ipp://Kyocera%20ECOSYS%20M2040dn%20(USB)._ipp._tcp.local/",
        **{'device-info': 'Kyocera ECOSYS M2040dn (driverless)', 'device-class': 'network'})
    dev_ipp_usb.type = "ipp"
    dev_ipp_usb.is_ipp_over_usb = True
    dev_ipp_usb.id_dict = {'MFG': 'Kyocera', 'MDL': 'ECOSYS M2040dn', 'SN': 'VCF9192281'}

    monkeypatch.setattr(ippusb, "get_active_device", lambda **kwargs: {
        "usb_MFG": "Kyocera",
        "usb_MDL": "ECOSYS M2040dn",
        "usb_SN": "VCF9192281",
        "usb_URI": "usb://Kyocera/ECOSYS%20M2040dn?serial=VCF9192281",
    })

    np, mock_widget, captured_models = _setup_physicaldevice_gui([dev_ipp_usb])
    np.on_tvNPDevices_cursor_changed(mock_widget)

    assert len(captured_models) == 1
    model = captured_models[0]
    entries = [model.get_value(model.get_iter(Gtk.TreePath(i)), 0) for i in range(len(model))]
    assert entries == ["IPP over USB", "USB"]
    assert np._physicaldevice_has_both_connections is True

    usb_dev = model.get_value(model.get_iter(Gtk.TreePath(1)), 1)
    assert usb_dev.type == "usb"
    assert usb_dev.uri == "usb://Kyocera/ECOSYS%20M2040dn?serial=VCF9192281"


def _setup_real_newprinter_gui_with_devices(devices):
    import os
    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    gui = newprinter.NewPrinterGUI()
    gui._host = "localhost"
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()
    gui.add_devices({d.uri: d for d in devices}, None, no_more=True)

    dev_model = gui.tvNPDevices.get_model()
    it = dev_model.get_iter_first()
    target_iter = None
    while it:
        phys = dev_model.get_value(it, 1)
        if phys is not None and phys.firsturi != '':
            target_iter = it
            break
        it = dev_model.iter_next(it)
    assert target_iter is not None
    path = dev_model.get_path(target_iter)
    gui.tvNPDevices.set_cursor(path, gui.tvNPDevices.get_column(0), False)
    gui.on_tvNPDevices_cursor_changed(gui.tvNPDevices)
    return gui


def test_ipp_usb_three_states_ui_behavior(monkeypatch):
    """Verify UI behavior across all three ipp-usb states:
    1. Not running (unreachable)
    2. Running but < 0.9.35 (404 on /version or 0.9.34)
    3. Running and 0.9.35+ (valid new version)
    """
    import json
    import dnssdresolve
    import ippusb

    def make_ipp_dev():
        dev = cupshelpers.Device(
            "ipp://Kyocera%20ECOSYS%20M2040dn%20(USB)._ipp._tcp.local/",
            **{'device-info': 'Kyocera ECOSYS M2040dn (driverless)',
               'device-class': 'network',
               'device-make-and-model': 'Kyocera ECOSYS M2040dn',
               'device-id': 'MFG:Kyocera;MDL:ECOSYS M2040dn;SN:VCF9192281;'})
        dev.type = "ipp"
        dev.address = "127.0.0.1"
        dev.is_ipp_over_usb = True
        return dev

    def make_usb_dev():
        dev = cupshelpers.Device(
            "usb://Kyocera/ECOSYS%20M2040dn?serial=VCF9192281",
            **{'device-info': 'Kyocera ECOSYS M2040dn',
               'device-class': 'direct',
               'device-make-and-model': 'Kyocera ECOSYS M2040dn',
               'device-id': 'MFG:Kyocera;MDL:ECOSYS M2040dn;SN:VCF9192281;'})
        dev.type = "usb"
        return dev

    # --- State 1: ipp-usb not running (unreachable) ---
    monkeypatch.setattr(ippusb, "_request", lambda *a, **kw: (None, None))
    gui_none = _setup_real_newprinter_gui_with_devices([make_usb_dev()])
    uri_model = gui_none.tvNPDeviceURIs.get_model()
    assert [uri_model.get_value(uri_model.get_iter(Gtk.TreePath(i)), 0)
            for i in range(len(uri_model))] == ["USB"]
    usb_row_dev = uri_model.get_value(uri_model.get_iter(Gtk.TreePath(0)), 1)
    assert getattr(usb_row_dev, '_legacy_usb_unavailable', False) is False
    assert gui_none.device_uri_select_function(
        gui_none.tvNPDeviceURIs.get_selection(), uri_model, Gtk.TreePath(0)) is True

    # --- State 2a: ipp-usb running, /version returns 404 (< 0.9.35) ---
    monkeypatch.setattr(ippusb, "_request", lambda m, p, **kw: (404, "Not Found"))
    gui_404 = _setup_real_newprinter_gui_with_devices([make_ipp_dev()])
    uri_model = gui_404.tvNPDeviceURIs.get_model()
    entries = [uri_model.get_value(uri_model.get_iter(Gtk.TreePath(i)), 0)
               for i in range(len(uri_model))]
    assert entries == ["IPP over USB", "USB"]
    assert gui_404._physicaldevice_has_both_connections is False

    ipp_row_dev = uri_model.get_value(uri_model.get_iter(Gtk.TreePath(0)), 1)
    usb_row_dev = uri_model.get_value(uri_model.get_iter(Gtk.TreePath(1)), 1)
    assert getattr(ipp_row_dev, '_legacy_usb_unavailable', False) is False
    assert getattr(usb_row_dev, '_legacy_usb_unavailable', False) is True

    # Cell renderer graying out (sensitive=False on row 1, True on row 0)
    cell = Gtk.CellRendererText()
    col = gui_404.tvNPDeviceURIs.get_column(0)
    gui_404.device_uri_cell_data_func(col, cell, uri_model, uri_model.get_iter(Gtk.TreePath(0)), None)
    assert cell.get_property('sensitive') is True
    gui_404.device_uri_cell_data_func(col, cell, uri_model, uri_model.get_iter(Gtk.TreePath(1)), None)
    assert cell.get_property('sensitive') is False

    # Selection rejected, no modal dialog, non-modal hint triggered, device stays IPP over USB
    warning_calls = []
    hint_calls = []
    monkeypatch.setattr(gui_404, "_show_legacy_usb_warning", lambda: warning_calls.append(True) or True)
    monkeypatch.setattr(gui_404, "_show_legacy_usb_unavailable_hint", lambda p=None: hint_calls.append(p))

    slct = gui_404.tvNPDeviceURIs.get_selection()
    assert gui_404.device_uri_select_function(slct, uri_model, Gtk.TreePath(0)) is True
    assert gui_404.device_uri_select_function(slct, uri_model, Gtk.TreePath(1)) is False
    assert len(hint_calls) == 1
    assert len(warning_calls) == 0

    # Even if cursor moves to row 1 (e.g. via set_cursor/keyboard), modal is NOT shown and selection restores to row 0
    gui_404.tvNPDeviceURIs.set_cursor(Gtk.TreePath(1), col, False)
    gui_404.on_tvNPDeviceURIs_cursor_changed(gui_404.tvNPDeviceURIs)
    assert len(warning_calls) == 0
    assert len(hint_calls) >= 2
    assert dnssdresolve.is_ipp_over_usb_device(gui_404.device) is True
    assert gui_404.tvNPDeviceURIs.get_cursor()[0] == Gtk.TreePath(0)

    # Hover / keyboard tooltip on row 1 vs row 0
    tooltip_texts = []
    mock_tooltip = MagicMock()
    mock_tooltip.set_text.side_effect = tooltip_texts.append
    monkeypatch.setattr(gui_404.tvNPDeviceURIs, "get_cursor", lambda: (Gtk.TreePath(0), col))
    assert gui_404.on_NPDeviceURIs_query_tooltip(gui_404.tvNPDeviceURIs, 0, 0, True, mock_tooltip) is False
    monkeypatch.setattr(gui_404.tvNPDeviceURIs, "get_cursor", lambda: (Gtk.TreePath(1), col))
    assert gui_404.on_NPDeviceURIs_query_tooltip(gui_404.tvNPDeviceURIs, 0, 0, True, mock_tooltip) is True
    assert len(tooltip_texts) == 1
    assert "0.9.35" in tooltip_texts[0]

    # USB-only printer while old ipp-usb is running must remain selectable
    gui_usb_only = _setup_real_newprinter_gui_with_devices([make_usb_dev()])
    usb_only_model = gui_usb_only.tvNPDeviceURIs.get_model()
    assert [usb_only_model.get_value(usb_only_model.get_iter(Gtk.TreePath(i)), 0)
            for i in range(len(usb_only_model))] == ["USB"]
    assert getattr(usb_only_model.get_value(usb_only_model.get_iter(Gtk.TreePath(0)), 1),
                   '_legacy_usb_unavailable', False) is False

    # --- State 2b: ipp-usb running, /version returns 200 "0.9.34" with both devices discovered ---
    monkeypatch.setattr(ippusb, "_request", lambda m, p, **kw: (200, "0.9.34") if p == "/version" else (404, ""))
    gui_0934 = _setup_real_newprinter_gui_with_devices([make_ipp_dev(), make_usb_dev()])
    uri_model_0934 = gui_0934.tvNPDeviceURIs.get_model()
    assert [uri_model_0934.get_value(uri_model_0934.get_iter(Gtk.TreePath(i)), 0)
            for i in range(len(uri_model_0934))] == ["IPP over USB", "USB"]
    assert getattr(uri_model_0934.get_value(uri_model_0934.get_iter(Gtk.TreePath(1)), 1),
                   '_legacy_usb_unavailable', False) is True

    # --- State 3: ipp-usb running, /version returns 200 "0.9.35" ---
    devices_resp = json.dumps({
        "data": [{
            "usb_MFG": "Kyocera",
            "usb_MDL": "ECOSYS M2040dn",
            "usb_SN": "VCF9192281",
            "usb_URI": "usb://Kyocera/ECOSYS%20M2040dn?serial=VCF9192281",
            "_ipp._tcp": {"printer": True, "TXT": ["usb_SER=VCF9192281"]},
        }]
    })
    def mock_req_new(m, p, **kw):
        if p == "/version":
            return 200, "0.9.35\n"
        if p == "/get/devices":
            return 200, devices_resp
        return 404, ""

    monkeypatch.setattr(ippusb, "_request", mock_req_new)
    gui_new = _setup_real_newprinter_gui_with_devices([make_ipp_dev()])
    uri_model_new = gui_new.tvNPDeviceURIs.get_model()
    assert [uri_model_new.get_value(uri_model_new.get_iter(Gtk.TreePath(i)), 0)
            for i in range(len(uri_model_new))] == ["IPP over USB", "USB"]
    assert gui_new._physicaldevice_has_both_connections is True
    usb_new_dev = uri_model_new.get_value(uri_model_new.get_iter(Gtk.TreePath(1)), 1)
    assert getattr(usb_new_dev, '_legacy_usb_unavailable', False) is False
    assert gui_new.device_uri_select_function(
        gui_new.tvNPDeviceURIs.get_selection(), uri_model_new, Gtk.TreePath(1)) is True


@pytest.mark.parametrize("host", ["2001:db8::42", "fe80::1%eth0", "[fe80::1%eth0]", "::1", "[::1]"])
def test_find_network_printer_keeps_ipv6_in_host_field(host):
    gui = newprinter.NewPrinterGUI.__new__(newprinter.NewPrinterGUI)
    gui.entNPTDevice = Gtk.Entry()
    gui.tvNPDevices = MagicMock()
    gui.devices_uri_iter = MagicMock()
    gui.btnNetworkFind = Gtk.Button()
    gui.lblNetworkFindNotFound = Gtk.Label()
    gui.setNPButtons = MagicMock()
    entry = Gtk.Entry()
    entry.connect("changed", gui.on_entNPTNetworkHostname_changed)

    for i in range(1, len(host) + 1):
        entry.set_text(host[:i])
        assert entry.get_text() == host[:i]
    gui.tvNPDevices.set_cursor.assert_not_called()
    assert gui.btnNetworkFind.get_sensitive()


@pytest.fixture
def network_find_gui(monkeypatch):
    monkeypatch.setenv("SYSTEM_CONFIG_PRINTER_UI", "ui")
    gui = newprinter.NewPrinterGUI()
    gui.dialog_mode = "printer"
    gui.start_fetching_devices = MagicMock()
    gui.fillDeviceTab()
    model = gui.tvNPDevices.get_model()
    gui.tvNPDevices.set_cursor(model.get_path(gui.devices_find_nw_iter))
    return gui


@pytest.mark.parametrize("host", ["cafe:9100", "dc1:9100", "[::1]:9100", "2001:db8:"])
def test_find_redirects_non_ipv6_colon_input_on_submit(network_find_gui, host):
    gui = network_find_gui
    for i in range(1, len(host) + 1):
        gui.entNPTNetworkHostname.set_text(host[:i])
        assert gui.entNPTNetworkHostname.get_text() == host[:i]

    with patch.object(newprinter.probe_printer, "PrinterFinder") as finder:
        gui.btnNetworkFind.clicked()
        finder.assert_not_called()

    model = gui.tvNPDevices.get_model()
    assert gui.tvNPDevices.get_cursor()[0] == model.get_path(gui.devices_uri_iter)
    assert gui.entNPTDevice.get_text() == host
    assert gui.entNPTNetworkHostname.get_text() == ""


@pytest.mark.parametrize("host", [
    "cafe:9100::1", "[::1]", "fe80::1%eth0", "[fe80::1%eth0]",
    "192.0.2.1", "printer.local",
])
def test_find_submits_valid_hosts(network_find_gui, host):
    gui = network_find_gui
    gui.entNPTNetworkHostname.set_text(host)
    with patch.object(newprinter.probe_printer, "PrinterFinder") as finder:
        gui.btnNetworkFind.clicked()
        finder.return_value.find.assert_called_once_with(host, ANY)


@pytest.mark.parametrize("text", ["ipp://[2001:db8::42]/ipp/print", "printer.local:9100"])
def test_find_network_printer_redirects_immediately(network_find_gui, text):
    gui = network_find_gui
    gui.entNPTNetworkHostname.set_text(text)
    model = gui.tvNPDevices.get_model()
    assert gui.tvNPDevices.get_cursor()[0] == model.get_path(gui.devices_uri_iter)
    assert gui.entNPTDevice.get_text() == text


@pytest.mark.parametrize("host, raw_host, uri_host", [
    ("2001:db8::42", "2001:db8::42", "[2001:db8::42]"),
    ("[2001:db8::42]", "2001:db8::42", "[2001:db8::42]"),
    ("fe80::1%eth0", "fe80::1%eth0", "[fe80::1%25eth0]"),
    ("[fe80::1%eth0]", "fe80::1%eth0", "[fe80::1%25eth0]"),
    ("192.0.2.1", "192.0.2.1", "192.0.2.1"),
    ("printer.local", "printer.local", "printer.local"),
])
def test_find_network_printer_probe_addresses(host, raw_host, uri_host):
    probe = newprinter.probe_printer
    finder = probe.PrinterFinder()
    found = []
    with patch.object(probe, "TimedOperation"):
        finder.find(host, found.append)
    finder._cached_attributes = {}
    with patch.object(probe.socket, "getaddrinfo", return_value=[]) as lookup:
        probe.open_socket(finder.hostname, 9100)
        lookup.assert_called_once_with(raw_host, 9100,
                                       probe.socket.AF_UNSPEC, probe.socket.SOCK_STREAM)
    with patch.object(probe, "open_socket") as connect:
        finder._probe_jetdirect()
        connect.assert_called_once_with(raw_host, 9100)
    with patch.object(probe, "LpdServer") as server, patch.object(probe.time, "sleep"):
        server.return_value.get_possible_queue_names.return_value = ["lp"]
        server.return_value.probe_queue.return_value = True
        finder._probe_lpd()
        server.assert_called_once_with(raw_host)
    with patch.object(probe.socket, "getaddrinfo", return_value=[]) as lookup, \
            patch.object(probe.cups, "Connection") as connection:
        connection.return_value.getPrinters.side_effect = cups.IPPError(0x0501, "unsupported")
        finder._probe_ipp()
        lookup.assert_called_once_with(raw_host, 631,
                                       probe.socket.AF_UNSPEC, probe.socket.SOCK_STREAM)
        connection.assert_called_once_with(host=raw_host)
    assert [d.uri for d in found] == [
        f"socket://{uri_host}:9100",
        f"lpd://{uri_host}/lp",
        f"ipp://{uri_host}:631/ipp",
    ]


def test_open_socket_preserves_explicit_port():
    probe = newprinter.probe_printer
    with patch.object(probe.socket, "getaddrinfo", return_value=[]) as lookup:
        probe.open_socket("printer.local:9101", 9100)
        lookup.assert_called_once_with("printer.local", "9101",
                                      probe.socket.AF_UNSPEC, probe.socket.SOCK_STREAM)
