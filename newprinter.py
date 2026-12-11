#!/usr/bin/python3

## system-config-printer

## Copyright (C) 2006, 2007, 2008, 2009, 2010, 2011, 2012, 2013, 2014, 2015 Red Hat, Inc.
## Authors:
##  Tim Waugh <twaugh@redhat.com>
##  Florian Festi <ffesti@redhat.com>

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

# config is generated from config.py.in by configure
import config

import authconn
import cupshelpers
from OpenPrintingRequest import OpenPrintingRequest

import errno
import sys, os, tempfile, time, re, http.client
import locale
import string
import subprocess
from timedops import *
import dbus
from gi.repository import Gdk
from gi.repository import Gtk
from gi.repository import Pango
import functools
import urllib.parse
import ipaddress

import cups

try:
    import pysmb
    PYSMB_AVAILABLE=True
except:
    PYSMB_AVAILABLE=False

import options
from gi.repository import GObject
from gi.repository import GLib
from gui import GtkGUI
from optionwidgets import OptionWidget
from debug import *
import probe_printer
import urllib.request, urllib.parse
from smburi import SMBURI
from errordialogs import *
from PhysicalDevice import PhysicalDevice
import firewallsettings
import asyncconn
import ppdsloader
import dnssdresolve
import ippusb
import installpackage
from vectorspinner import VectorSpinner

import gettext
gettext.install(domain=config.PACKAGE, localedir=config.localedir)

HTTPS_TIMEOUT = 15.0

TEXT_adjust_firewall = _("The firewall may need adjusting in order to "
                         "detect network printers.  Adjust the "
                         "firewall now?")
TEXT_legacy_usb_unavailable_hint = _(
    "Legacy USB is unavailable with your current ipp-usb version. "
    "A newer ipp-usb (0.9.35 or later) is recommended.")

def validDeviceURI (uri):
    """Returns True is the provided URI is valid."""
    (scheme, rest) = urllib.parse.splittype (uri)
    if scheme is None or scheme == '':
        return False
    return True

# Both the printer properties window and the new printer window
# need to be able to drive 'class members' selections.
def moveClassMembers(treeview_from, treeview_to):
    selection = treeview_from.get_selection()
    model_from, rows = selection.get_selected_rows()
    rows = [Gtk.TreeRowReference.new(model_from, row) for row in rows]

    model_to = treeview_to.get_model()

    for row in rows:
        path = row.get_path()
        iter = model_from.get_iter(path)
        row_data = model_from.get(iter, 0)
        model_to.append(row_data)
        model_from.remove(iter)

def getCurrentClassMembers(treeview):
    model = treeview.get_model()
    iter = model.get_iter_first()
    result = []
    while iter:
        result.append(model.get(iter, 0)[0])
        iter = model.iter_next(iter)
    result.sort()
    return result

def checkNPName(printers, name):
    if not name: return False
    name = name.lower()
    for printer in printers.values():
        if not printer.discovered and printer.name.lower()==name:
            return False
    return True

def ready (win, cursor=None):
    try:
        gdkwin = win.get_window()
        if gdkwin:
            gdkwin.set_cursor (cursor)
            while Gtk.events_pending ():
                Gtk.main_iteration ()
    except:
        nonfatalException ()

def busy (win):
    ready (win, Gdk.Cursor.new(Gdk.CursorType.WATCH))

def on_delete_just_hide (widget, event):
    widget.hide ()
    return True # stop other handlers

def _singleton (x):
    """If we don't know whether getPPDs() or getPPDs2() was used, this
    function can unwrap an item from a list in either case."""
    if isinstance (x, list):
        return x[0]
    return x

def download_gpg_fingerprint(url):
    """Get GPG fingerprint from URL.

    Check that the URL is HTTPS with a valid and trusted server
    certificate, read it, extract the GPG fingerprint from it, and return
    it. Return None if the URL is invalid, not trusted, or the fingerprint
    can't be found.
    """
    if not url.startswith('https://'):
        debugprint('Not a https fingerprint URL: %s, ignoring driver' % url)
        return None

    content = None
    try:
        with urllib.request.urlopen(url, timeout=HTTPS_TIMEOUT) as resp:
            if resp.status == 200:
                content = resp.read().decode('utf-8')
    except Exception as e:
        debugprint('Cannot retrieve %s: %s' % (url, e))

    if content is None:
        debugprint('Cannot retrieve %s' % url)
        return None

    keyid_re = re.compile(r' ((?:(?:[0-9A-F]{4})(?:\s+|$)){10})$', re.M)

    m = keyid_re.search(content)
    if m:
        return m.group(1).strip().replace(' ','')

    return None

def _normalize_uri(uri):
    """
    Normalize a device URI for comparison by lowercasing the scheme
    and injecting default network ports if missing (e.g. socket -> 9100).
    """
    if not uri:
        return ""

    try:
        parsed = urllib.parse.urlsplit(uri)
        scheme = parsed.scheme.lower()
        netloc = parsed.netloc
        port = parsed.port
    except ValueError:
        return uri

    if port is None:
        default_ports = {
            "http": 80,
            "https": 443,
            "ipp": 631,
            "ipps": 631,
            "socket": 9100,
            "lpd": 515
        }
        if scheme in default_ports:
            netloc = f"{netloc}:{default_ports[scheme]}"

    return urllib.parse.urlunsplit((scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def _protocol_from_dnssd_uri(uri):
    return PhysicalDevice._protocol_from_uri(uri)


def _canonical_dnssd_uri(uri):
    return PhysicalDevice._canonical_uri(uri)

def _device_from_object(dev, is_printer=False):
    if isinstance(dev, cupshelpers.Device):
        return dev

    uri = getattr(dev, 'device_uri' if is_printer else 'uri', '')
    if not uri:
        return None

    kw = {}

    dev_id = getattr(dev, 'id', None) or getattr(dev, 'device_id', None)
    if dev_id:
        kw['device-id'] = dev_id

    make_and_model = getattr(dev, 'make_and_model', None) or getattr(dev, 'device_make_and_model', None)
    if make_and_model:
        kw['device-make-and-model'] = make_and_model

    info = getattr(dev, 'info', None) or getattr(dev, 'device_info', None)
    if info:
        kw['device-info'] = info

    location = getattr(dev, 'location', None) or getattr(dev, 'device_location', None)
    if location:
        kw['device-location'] = location

    dev_class = getattr(dev, 'device_class', None)
    if not dev_class:
        scheme = uri.split(':', 1)[0].lower() if uri else ''
        if scheme in ('ipp', 'ipps', 'socket', 'lpd', 'http', 'https', 'dnssd', 'mdns'):
            dev_class = 'network'
        elif scheme in ('usb', 'parallel', 'serial'):
            dev_class = 'direct'
    if dev_class:
        kw['device-class'] = dev_class

    try:
        c_dev = cupshelpers.Device(uri, **kw)
        if hasattr(dev, 'address'):
            c_dev.address = dev.address
        if hasattr(dev, 'hostname'):
            c_dev.hostname = dev.hostname
        return c_dev
    except (ValueError, TypeError, AttributeError) as e:
        debugprint("Failed to construct Device from object: %s" % e)
        return None

def _same_physical_device(p1, p2):
    if p1 is None or p2 is None:
        return False
    if hasattr (p1, 'is_literal_ip') and hasattr (p2, 'is_literal_ip'):
        if p1.is_literal_ip () != p2.is_literal_ip ():
            return False
    if hasattr (p1, '_dnssd_instance') and hasattr (p2, '_dnssd_instance'):
        if p1._dnssd_instance and p2._dnssd_instance:
            if p1._dnssd_instance == p2._dnssd_instance:
                return True
            return False
    if p1.dnssd_hostname and p2.dnssd_hostname and p1.dnssd_hostname == p2.dnssd_hostname:
        return True
    if p1.sn and p2.sn and p1.sn == p2.sn:
        return True
    try:
        return p1 == p2
    except (TypeError, AttributeError, ValueError) as e:
        debugprint("Error comparing physical devices: %s" % e)
        return False

def _filter_configured_devices(discovered_devices, configured_printers):
    """
    Filter out already configured printers from the discovered devices list.
    Matching is performed per physical printer: if any connection of a discovered
    printer matches a configured queue (by URI, DNS-SD service name, or serial),
    all connections belonging to that physical printer are hidden.
    """
    if not configured_printers:
        return list(discovered_devices)

    configured_uris = set()
    configured_dnssd = set()
    configured_serials = set()

    for p in configured_printers.values():
        uri = getattr(p, 'device_uri', "")
        if not uri:
            continue
        configured_uris.add(_normalize_uri(uri))
        c_dev = _device_from_object(p, is_printer=True)
        if c_dev is not None:
            try:
                p_conf = PhysicalDevice(c_dev)
                if p_conf.dnssd_hostname:
                    configured_dnssd.add(p_conf.dnssd_hostname)
                if p_conf.sn:
                    configured_serials.add(p_conf.sn)
            except (ValueError, TypeError, AttributeError, OSError) as e:
                debugprint("Could not create PhysicalDevice for configured queue %s: %s" % (uri, e))

    if not configured_uris:
        return list(discovered_devices)

    groups = []
    phys_list = []

    for d in discovered_devices:
        c_dev = _device_from_object(d)
        new_phys = None
        if c_dev is not None:
            try:
                new_phys = PhysicalDevice(c_dev)
            except (ValueError, TypeError, AttributeError, OSError) as e:
                debugprint("Could not create PhysicalDevice for discovered device %s: %s" % (getattr(d, 'uri', ''), e))
                new_phys = None
        matched = False
        if new_phys is not None:
            for i, p in enumerate(phys_list):
                if _same_physical_device(p, new_phys):
                    try:
                        p.add_device(c_dev)
                    except ValueError as e:
                        debugprint("Device %s could not be merged into physical device: %s" % (getattr(d, 'uri', ''), e))
                    groups[i].append(d)
                    matched = True
                    break
        if not matched:
            phys_list.append(new_phys)
            groups.append([d])

    filtered_devices = []
    for i, group in enumerate(groups):
        p = phys_list[i]
        is_configured = False

        # 1. Exact normalized URI match for any device in this physical printer group
        for d in group:
            uri = getattr(d, 'uri', '')
            if uri and _normalize_uri(uri) in configured_uris:
                is_configured = True
                debugprint("Suppressing physical device due to configured URI match: %s" % uri)
                break

        # 2. DNS-SD service name or serial number match
        if not is_configured and p is not None:
            if p.dnssd_hostname and p.dnssd_hostname in configured_dnssd:
                is_configured = True
                debugprint("Suppressing physical device due to configured DNS-SD match: %s" % p.dnssd_hostname)
            elif p.sn and p.sn in configured_serials:
                is_configured = True
                debugprint("Suppressing physical device due to configured serial match: %s" % p.sn)

        if not is_configured:
            filtered_devices.extend(group)

    return filtered_devices


def _get_driver_name_from_ppd(ppd, ppds_cache):
    """Return a human-readable name for the selected driver."""
    if ppd == 'raw':
        return _("Raw Queue")

    if isinstance(ppd, str) and ppd.startswith('driverless:'):
        return "Driverless IPP"

    if isinstance(ppd, cups.PPD):
        attr = ppd.findAttr("NickName")
        if not attr:
            attr = ppd.findAttr("modelName")
        return attr.value if (attr and attr.value) else ""

    if isinstance(ppd, str) and ppd:
        try:
            info = ppds_cache.getInfoFromPPDName(ppd)
            if "ppd-make-and-model" in info:
                return _singleton(info["ppd-make-and-model"])
        except KeyError:
            pass
        return ppd

    return ""

def _is_literal_ip_host(uri):
    return PhysicalDevice._is_literal_ip_uri(uri)

def _classify_network_device(device, physdev=None):
    if isinstance(device, PhysicalDevice):
        physdev = device
        devs = device.get_devices()
        device = devs[0] if devs else None

    if not device or not hasattr(device, 'uri') or not device.uri:
        return 'LEGACY'

    uri = device.uri
    scheme = uri.split(':', 1)[0].lower() if uri else ''

    if scheme in ('bjnp', 'bluetooth'):
        return 'LEGACY'

    if scheme in ('dnssd', 'mdns'):
        return 'DNS_SD'

    if _is_literal_ip_host(uri):
        return 'LEGACY'

    return 'DNS_SD'


def _has_netloc(uri):
    """
    Check if a URI has a network location (netloc), i.e., a proper host.

    Bare CUPS backend identifiers like 'beh', 'ipp', 'socket', 'lpd', etc.
    have no netloc and are not real printer URIs. They should be ignored.

    Real printer URIs like 'ipps://printer._ipps._tcp.local/' or
    'socket://192.168.1.102:9100' have a netloc.
    """
    if not uri:
        return False
    try:
        parsed = urllib.parse.urlsplit(uri)
        return parsed.netloc != ''
    except ValueError:
        return False


def _device_connection_sort_key(device):
    if device.type == 'ipps':
        return 0
    if device.type == 'ipp':
        return 1
    return 2


class NewPrinterGUI(GtkGUI):

    __gsignals__ = {
        'destroy':          (GObject.SignalFlags.RUN_LAST, None, ()),
        'printer-added' :   (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'printer-modified': (GObject.SignalFlags.RUN_LAST, None,
                             (str,    # printer name
                              bool,)), # PPD modified?
        'driver-download-checked': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'dialog-canceled':  (GObject.SignalFlags.RUN_LAST, None, ()),
        }

    # Page numbers used to name the different stages
    PAGE_DESCRIBE_PRINTER = 0
    PAGE_SELECT_DEVICE = 1
    PAGE_SELECT_INSTALL_METHOD = 2
    PAGE_CHOOSE_DRIVER_FROM_DB = 3
    PAGE_CHOOSE_CLASS_MEMBERS = 4
    PAGE_APPLY = 5
    PAGE_INSTALLABLE_OPTIONS = 6
    PAGE_DOWNLOAD_DRIVER = 7

    # Values returned by _handlePrinterInstallationMode() and
    # related sub-functions, to know whether to continue the
    # execution of the remaining logic from calling functions
    INSTALL_RESULT_DONE = True
    INSTALL_RESULT_OPS_PENDING = False

    new_printer_device_tabs = {
        "parallel" : 0, # empty tab
        "usb" : 0,
        "bluetooth" : 0,
        "hal" : 0,
        "beh" : 0,
        "hp" : 0,
        "hpfax" : 0,
        "dnssd" : 0,
        "ipp" : 0,
        "ipps" : 0,
        "socket": 0,
        "lpd" : 3,
        "scsi" : 4,
        "serial" : 5,
        "smb" : 6,
        "network": 7,
        }

    def __init__(self):
        GObject.GObject.__init__ (self)
        self.language = locale.getlocale (locale.LC_MESSAGES)

        self.options = {} # keyword -> Option object
        self.changed = set()
        self.conflicts = set()
        self.device = None
        self.ppd = None
        self.remotecupsqueue = False
        self.exactdrivermatch = False
        self.installable_options = False
        self.ppdsloader = None
        self.installed_driver_files = []
        self.driverless_ppds = {}
        self.searchedfordriverpackages = False
        self.founddownloadabledrivers = False
        self.founddownloadableppd = False
        self.downloadable_driver_for_printer = None
        self.downloadable_printers = []
        self._cached_driverless_ppd = None
        self._cached_driverless_ppd_name = None
        self.physicaldevice = None
        self._physicaldevice_has_both_connections = False
        self._cancelled = False
        self._blocking_operation_depth = 0
        self._blocking_busy_stack = []
        self._pending_network_discovery = None
        self._deferred_network_discovery = None
        self.nextnptab_rerun = False
        self.printers = {} # set in init()
        self.recommended_model_selected = False
        self._installdialog = None

        self.getWidgets({"NewPrinterWindow":
                             ["NewPrinterWindow",
                              "ntbkNewPrinter",
                              "btnNPBack",
                              "btnNPForward",
                              "btnNPApply",
                              "btnNPCancel",
                              "spinner",
                              "entNPName",
                              "entNPDescription",
                              "entNPDriver",
                              "btnNPChooseDriver",
                              "entNPLocation",
                              "isSharedCbx",
                              "tvNPDevices",
                              "ntbkNPType",
                              "lblNPDeviceDescription",
                              "expNPDeviceURIs",
                              "tvNPDeviceURIs",
                              "cmbNPTSerialBaud",
                              "cmbNPTSerialParity",
                              "cmbNPTSerialBits",
                              "cmbNPTSerialFlow",
                              "btnNPTLpdProbe",
                              "entNPTLpdHost",
                              "entNPTLpdQueue",
                              "entNPTJetDirectHostname",
                              "entNPTJetDirectPort",
                              "entSMBURI",
                              "btnSMBBrowse",
                              "tblSMBAuth",
                              "rbtnSMBAuthPrompt",
                              "rbtnSMBAuthSet",
                              "entSMBUsername",
                              "entSMBPassword",
                              "btnSMBVerify",
                              "entNPTNetworkHostname",
                              "btnNetworkFind",
                              "lblNetworkFindSearching",
                              "lblNetworkFindNotFound",
                              "entNPTDevice",
                              "tvNCMembers",
                              "tvNCNotMembers",
                              "btnNCAddMember",
                              "btnNCDelMember",
                              "ntbkPPDSource",
                              "rbtnNPPPD",
                              "tvNPMakes",
                              "entryNPModelsSearch",
                              "rbtnNPFoomatic",
                              "filechooserPPD",
                              "rbtnNPDownloadableDriverSearch",
                              "entNPDownloadableDriverSearch",
                              "btnNPDownloadableDriverSearch",
                              "btnNPDownloadableDriverSearch_label",
                              "cmbNPDownloadableDriverFoundPrinters",
                              "tvNPModels",
                              "tvNPDrivers",
                              "rbtnChangePPDasIs",
                              "rbtnChangePPDKeepSettings",
                              "scrNPInstallableOptions",
                              "vbNPInstallOptions",
                              "tvNPDownloadableDrivers",
                              "ntbkNPDownloadableDriverProperties",
                              "lblNPDownloadableDriverSupplier",
                              "cbNPDownloadableDriverSupplierVendor",
                              "lblNPDownloadableDriverLicense",
                              "cbNPDownloadableDriverLicensePatents",
                              "cbNPDownloadableDriverLicenseFree",
                              "lblNPDownloadableDriverDescription",
                              "lblNPDownloadableDriverSupportContacts",
                              "hsDownloadableDriverPerfText",
                              "hsDownloadableDriverPerfLineArt",
                              "hsDownloadableDriverPerfGraphics",
                              "hsDownloadableDriverPerfPhoto",
                              "lblDownloadableDriverPerfTextUnknown",
                              "lblDownloadableDriverPerfLineArtUnknown",
                              "lblDownloadableDriverPerfGraphicsUnknown",
                              "lblDownloadableDriverPerfPhotoUnknown",
                              "frmNPDownloadableDriverLicenseTerms",
                              "tvNPDownloadableDriverLicense",
                              "rbtnNPDownloadLicenseYes",
                              "rbtnNPDownloadLicenseNo"],
                         "WaitWindow":
                             ["WaitWindow",
                              "lblWait"],
                         "SMBBrowseDialog":
                             ["SMBBrowseDialog",
                              "tvSMBBrowser",
                              "btnSMBBrowseOk"]},

                        domain=config.PACKAGE)

        self.readonly_css = Gtk.CssProvider()
        self.readonly_css.load_from_data(b"""
        entry.readonly {
            color: #777;
            background-color: #eee;
        }
        """)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(),
            self.readonly_css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        # Fill in liststores for combo-box widgets
        for (widget,
             opts) in [(self.cmbNPTSerialBaud,
                        [[_("Default"), ""],
                         ["1200", "1200"],
                         ["2400", "2400"],
                         ["4800", "4800"],
                         ["9600", "9600"],
                         ["19200", "19200"],
                         ["38400", "38400"],
                         ["57600", "57600"],
                         ["115200", "115200"]]),

                       (self.cmbNPTSerialParity,
                        [[_("Default"), ""],
                         [_("None"), "none"],
                         [_("Odd"), "odd"],
                         [_("Even"), "even"]]),

                       (self.cmbNPTSerialBits,
                        [[_("Default"), ""],
                         ["8", "8"],
                         ["7", "7"]]),

                       (self.cmbNPTSerialFlow,
                        [[_("Default"), ""],
                         [_("None"), "none"],
                         [_("XON/XOFF (Software)"), "soft"],
                         [_("RTS/CTS (Hardware)"), "hard"],
                         [_("DTR/DSR (Hardware)"), "hard"]]),

                       ]:
            store = Gtk.ListStore (str, str)
            for row in opts:
                store.append (row)

            widget.set_model (store)
            cell = Gtk.CellRendererText ()
            widget.clear ()
            widget.pack_start (cell, True)
            widget.add_attribute (cell, 'text', 0)

        # Set up some lists
        m = Gtk.SelectionMode.MULTIPLE
        s = Gtk.SelectionMode.SINGLE
        b = Gtk.SelectionMode.BROWSE
        for name, model, treeview, selection_mode in (
            (_("Members of this class"), Gtk.ListStore(str),
             self.tvNCMembers, m),
            (_("Others"), Gtk.ListStore(str), self.tvNCNotMembers, m),
            (_("Devices"), Gtk.ListStore(str, GObject.TYPE_PYOBJECT, bool), self.tvNPDevices, s),
            (_("Connections"), Gtk.ListStore(str), self.tvNPDeviceURIs, s),
            (_("Makes"), Gtk.ListStore(str, str), self.tvNPMakes,s),
            (_("Models"), Gtk.ListStore(str, str), self.tvNPModels,s),
            (_("Drivers"), Gtk.ListStore(str), self.tvNPDrivers,s),
            (_("Downloadable Drivers"), Gtk.ListStore(str),
             self.tvNPDownloadableDrivers, b),
            ):

            cell = Gtk.CellRendererText()
            column = Gtk.TreeViewColumn(name, cell, text=0)
            treeview.set_model(model)
            treeview.append_column(column)
            treeview.get_selection().set_mode(selection_mode)

        # Set cell data function for device list to style placeholder rows
        self.tvNPDevices.get_column(0).set_cell_data_func(
            self.tvNPDevices.get_column(0).get_cells()[0],
            self.device_cell_data_func, None)

        self._legacy_usb_popover = None
        uri_col = self.tvNPDeviceURIs.get_column(0)
        uri_col.set_cell_data_func(
            uri_col.get_cells()[0],
            self.device_uri_cell_data_func, None)
        self.tvNPDeviceURIs.get_selection().set_select_function(
            self.device_uri_select_function, None)
        self.tvNPDeviceURIs.set_has_tooltip(True)
        self.tvNPDeviceURIs.connect("query-tooltip",
                                    self.on_NPDeviceURIs_query_tooltip)

        # Set up filter for Models list
        self.models_liststore = self.tvNPModels.get_model()
        self.models_filter = self.models_liststore.filter_new()
        self.models_filter.set_visible_func(self.models_visible_func)
        self.tvNPModels.set_model(self.models_filter)
        self.entryNPModelsSearch.connect("changed", self.on_entryNPModelsSearch_changed)

        # Since some dialogs are reused we can't let the delete-event's
        # default handler destroy them
        self.SMBBrowseDialog.connect ("delete-event", on_delete_just_hide)
        self.WaitWindow_handler = self.WaitWindow.connect ("delete-event",
                                                           on_delete_just_hide)

        self.ntbkNewPrinter.set_show_tabs(False)
        self.ntbkPPDSource.set_show_tabs(False)
        self.ntbkNPType.set_show_tabs(False)
        self.ntbkNPDownloadableDriverProperties.set_show_tabs(False)

        self.spinner_count = 0
        if hasattr(self, 'spinner') and self.spinner is not None:
            self.spinner.hide()
            self.spinner.set_no_show_all(True)

        # Overlay for centered spinner across all wizard pages (e.g. Apply, Describe)
        ntbk_parent = self.ntbkNewPrinter.get_parent() if hasattr(self, 'ntbkNewPrinter') and self.ntbkNewPrinter is not None else None
        if ntbk_parent is not None:
            self._overlay = Gtk.Overlay()
            ntbk_parent.remove(self.ntbkNewPrinter)
            self._overlay.add(self.ntbkNewPrinter)
            ntbk_parent.pack_start(self._overlay, True, True, 0)
            ntbk_parent.reorder_child(self._overlay, 0)

            self._overlay_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            self._overlay_vbox.set_halign(Gtk.Align.CENTER)
            self._overlay_vbox.set_valign(Gtk.Align.CENTER)
            self._overlay_vbox.set_vexpand(True)
            self._overlay_vbox.set_hexpand(True)

            self._overlay_spinner = VectorSpinner(size=48)
            self._overlay_spinner.set_halign(Gtk.Align.CENTER)

            self._overlay_label = Gtk.Label()
            self._overlay_label.set_use_markup(True)
            self._overlay_label.set_halign(Gtk.Align.CENTER)
            self._overlay_label.set_justify(Gtk.Justification.CENTER)

            self._overlay_vbox.pack_start(self._overlay_spinner, False, False, 0)
            self._overlay_vbox.pack_start(self._overlay_label, False, False, 0)

            self._overlay_vbox.set_no_show_all(True)
            self._overlay_vbox.hide()
            self._overlay.add_overlay(self._overlay_vbox)
            self._overlay.show()
            self.ntbkNewPrinter.show()
        else:
            self._overlay = None
            self._overlay_vbox = None
            self._overlay_spinner = None
            self._overlay_label = None

        # Set up OpenPrinting widgets.
        self.opreq = None
        self.opreq_handlers = None
        combobox = self.cmbNPDownloadableDriverFoundPrinters
        cell = Gtk.CellRendererText()
        combobox.pack_start (cell, True)
        combobox.add_attribute(cell, 'text', 0)
        if config.DOWNLOADABLE_ONLYFREE:
            for widget in [self.cbNPDownloadableDriverLicenseFree,
                           self.cbNPDownloadableDriverLicensePatents]:
                widget.hide ()
        if os.path.exists('/etc/apt/sources.list') or os.path.exists(
            '/etc/apt/sources.list.d'):
            config.packagesystem = 'deb'
            self.packageinstaller = 'apt'
        elif os.path.exists('/etc/yum.conf'):
            config.packagesystem = 'rpm'
            self.packageinstaller = 'yum'
        else:
            # No known package system, so we only load single PPDs via
            # OpenPrinting
            config.DOWNLOADABLE_ONLYPPD = True

        def protect_toggle (toggle_widget):
            active = getattr (toggle_widget, 'protect_active', None)
            if active is not None:
                toggle_widget.set_active (active)

        for widget in [self.cbNPDownloadableDriverSupplierVendor,
                       self.cbNPDownloadableDriverLicenseFree,
                       self.cbNPDownloadableDriverLicensePatents]:
            widget.connect ('clicked', protect_toggle)

        for widget in [self.hsDownloadableDriverPerfText,
                       self.hsDownloadableDriverPerfLineArt,
                       self.hsDownloadableDriverPerfGraphics,
                       self.hsDownloadableDriverPerfPhoto]:
            widget.connect ('change-value',
                            lambda x, y, z: True)

        # Device list
        slct = self.tvNPDevices.get_selection ()
        slct.set_select_function (self.device_select_function, None)
        self.tvNPDevices.set_row_separator_func (self.device_row_separator_fn, None)
        self.tvNPDevices.connect ("row-activated", self.device_row_activated)
        self.tvNPDevices.connect ("row-expanded", self.device_row_expanded)

        # Searching spinner — placed in a Gtk.Stack alongside the Description
        # notebook. This prevents the left and right panes from resizing when
        # switching between them, as the Stack maintains the max size of both.
        vbNPDevices = self.ntbkNPType.get_parent ()
        if vbNPDevices is not None:
            self._searching_stack = Gtk.Stack()
            self._searching_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
            self._searching_stack.set_homogeneous(True)

            vbNPDevices.remove(self.ntbkNPType)
            self._searching_stack.add_named(self.ntbkNPType, "notebook")

            self._searching_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            self._searching_vbox.set_halign(Gtk.Align.CENTER)
            self._searching_vbox.set_valign(Gtk.Align.CENTER)
            self._searching_vbox.set_vexpand(True)
            self._searching_vbox.set_hexpand(True)

            self._searching_spinner = VectorSpinner (size=48)
            self._searching_spinner.set_halign(Gtk.Align.CENTER)

            self._searching_label = Gtk.Label()
            self._searching_label.set_use_markup(True)
            self._searching_label.set_halign(Gtk.Align.CENTER)
            self._searching_label.set_justify(Gtk.Justification.CENTER)
            self._searching_vbox.pack_start(self._searching_spinner, False, False, 0)
            self._searching_vbox.pack_start(self._searching_label, False, False, 0)

            self._searching_stack.add_named(self._searching_vbox, "spinner")
            vbNPDevices.pack_start(self._searching_stack, True, True, 0)
            vbNPDevices.reorder_child(self._searching_stack, 0)
            self._searching_stack.show_all ()

            # Start with the notebook visible
            self._searching_stack.set_visible_child_name("notebook")
        else:
            self._searching_spinner = None

        # Devices expander
        self.expNPDeviceURIs.connect ("notify::expanded",
                                      self.on_expNPDeviceURIs_expanded)
        self.expNPDeviceURIs.set_expanded(1)

        # SMB browser
        self.smb_store = Gtk.TreeStore (GObject.TYPE_PYOBJECT)
        self.btnSMBBrowse.set_sensitive (True)
        if not PYSMB_AVAILABLE:
            self.btnSMBBrowse.set_tooltip_text (_("Browsing requires pysmbc "
                                                  "module"))
        self.tvSMBBrowser.set_model (self.smb_store)

        # SMB list columns
        col = Gtk.TreeViewColumn (_("Share"))
        cell = Gtk.CellRendererText ()
        col.pack_start (cell, False)
        col.set_cell_data_func (cell, self.smbbrowser_cell_share, None)
        self.tvSMBBrowser.append_column (col)

        col = Gtk.TreeViewColumn (_("Comment"))
        cell = Gtk.CellRendererText ()
        col.pack_start (cell, False)
        col.set_cell_data_func (cell, self.smbbrowser_cell_comment, None)
        self.tvSMBBrowser.append_column (col)

        slct = self.tvSMBBrowser.get_selection ()
        slct.set_select_function (self.smb_select_function, None)

        self.SMBBrowseDialog.set_transient_for(self.NewPrinterWindow)

        self.tvNPDrivers.set_has_tooltip(True)
        self.tvNPDrivers.connect("query-tooltip", self.on_NPDrivers_query_tooltip)

        ppd_filter = Gtk.FileFilter()
        ppd_filter.set_name(_("PostScript Printer Description files (*.ppd, *.PPD, *.ppd.gz, *.PPD.gz, *.PPD.GZ)"))
        ppd_filter.add_pattern("*.ppd")
        ppd_filter.add_pattern("*.PPD")
        ppd_filter.add_pattern("*.ppd.gz")
        ppd_filter.add_pattern("*.PPD.gz")
        ppd_filter.add_pattern("*.PPD.GZ")
        self.filechooserPPD.add_filter(ppd_filter)

        ppd_filter = Gtk.FileFilter()
        ppd_filter.set_name(_("All files (*)"))
        ppd_filter.add_pattern("*")
        self.filechooserPPD.add_filter(ppd_filter)

        self.device_selected = -1
        self.dialog_mode = "printer"
        self.connect_signals ()
        debugprint ("+%s" % self)

    def __del__ (self):
        debugprint ("-%s" % self)

    def do_destroy (self):
        debugprint ("DESTROY: %s" % self)
        if self.SMBBrowseDialog:
            self.SMBBrowseDialog.destroy ()
            self.SMBBrowseDialog = None

        if self.NewPrinterWindow:
            self.NewPrinterWindow.destroy ()
            self.NewPrinterWindow = None

        if self.WaitWindow:
            self.WaitWindow.destroy ()
            self.WaitWindow = None

    def inc_spinner_task (self):
        pass

    def dec_spinner_task (self):
        pass

    def show_IPP_Error (self, exception, message):
        debugprint ("%s: IPP error dialog (%s, %s)" % (self, repr (exception),
                                                       message))
        return show_IPP_Error (exception, message, parent=self.NewPrinterWindow)

    def option_changed(self, option):
        if option.is_changed():
            self.changed.add(option)
        else:
            self.changed.discard(option)

        if option.conflicts:
            self.conflicts.add(option)
        else:
            self.conflicts.discard(option)
        self.setDataButtonState()

        return

    def setDataButtonState(self):
        self.btnNPForward.set_sensitive(not bool(self.conflicts))

    def makeNameUnique(self, name):
        """Make a suggested queue name valid and unique."""
        name = name.replace (" ", "-")
        name = name.replace ("/", "-")
        name = name.replace ("#", "-")
        if not checkNPName (self.printers, name):
            suffix=2
            while not checkNPName (self.printers, name + "-" + str (suffix)):
                suffix += 1
                if suffix == 100:
                    break
            name += "-" + str (suffix)
        return name

    def _makeDuplicateNameUnique(self, name):
        """Make a duplicate queue name from the existing queue name."""
        name = name.replace (" ", "-")
        name = name.replace ("/", "-")
        name = name.replace ("#", "-")
        match = re.search (r"-(\d+)$", name)
        if match:
            suffix = int (match.group (1)) + 1
            name = name[:match.start ()]
        else:
            suffix = 1

        while not checkNPName (self.printers, name + "-" + str (suffix)):
            suffix += 1
            if suffix == 100:
                break

        return name + "-" + str (suffix)

    def destroy (self):
        self.emit ('destroy')

    def init(self, dialog_mode, device_uri=None, name=None, ppd=None,
             devid="", host=None, encryption=None, parent=None, xid=0,
             description="", location="", is_shared=False,
             discovered_device=None):
        self.parent = parent
        if not self.parent:
            self.NewPrinterWindow.set_focus_on_map (False)

        self.dialog_mode = dialog_mode
        self.duplicate_driver_selection = False
        self._device_uri = device_uri
        self.orig_ppd = ppd
        self.devid = devid
        self.discovered_device = discovered_device
        self._host = host
        self._encryption = encryption
        self._name = name
        self._description = description
        self._location = location
        self._is_shared = is_shared
        if not host:
            self._host = cups.getServer ()
        if not encryption:
            self._encryption = cups.getEncryption ()

        self.options = {} # keyword -> Option object
        self.changed = set()
        self.conflicts = set()
        self.fetchDevices_conn = None
        self.ppds = None
        self.ppdsmatch_result = None
        self.printer_finder = None
        self._cached_driverless_ppd = None
        self._cached_driverless_ppd_name = None
        self.physicaldevice = None
        self._physicaldevice_has_both_connections = False
        self._cancelled = False
        self._op_abandoned = False
        self._set_wizard_busy(False)

        if not self._validInitParameters ():
            raise RuntimeError

        # Get a current list of printers so that we can know whether
        # the chosen name is unique.
        try:
            self.cups = authconn.Connection (parent=self.NewPrinterWindow,
                                             host=self._host,
                                             encryption=self._encryption)
        except cups.HTTPError as e:
            (s,) = e.args
            show_HTTP_Error (s, self.parent)
            return False
        except RuntimeError:
            show_HTTP_Error (-1, self.parent)
            return False
        except Exception as e:
            nonfatalException (e)
            return False

        self.cups._begin_operation (_("fetching server settings"))
        try:
            server_settings = self.cups.adminGetServerSettings()
        except cups.IPPError as e:
            (e, m) = e.args
            show_IPP_Error(e, m, self._parent)
            self.cups._end_operation ()
            raise

        self.cups._end_operation ()
        self.isShared = server_settings.get (cups.CUPS_SERVER_SHARE_PRINTERS,
                                                '0') == '1'

        try:
            self.printers = cupshelpers.getPrinters (self.cups)
        except cups.IPPError as e:
            (e, m) = e.args
            show_IPP_Error (e, m, parent=self.parent)
            return False

        # Initialise widgets.
        self.lblNetworkFindSearching.hide ()
        self.entNPTNetworkHostname.set_sensitive (True)
        self.entNPTNetworkHostname.set_text ('')
        self.btnNetworkFind.set_sensitive (True)
        self.lblNetworkFindNotFound.hide ()

        # Clear out any previous list of makes.
        model = self.tvNPMakes.get_model()
        model.clear()

        combobox = self.cmbNPDownloadableDriverFoundPrinters
        combobox.set_model (Gtk.ListStore (str, str))
        self.entNPDownloadableDriverSearch.set_text ('')
        label = self.btnNPDownloadableDriverSearch_label
        label.set_text (_("Search"))

        self.entNPTJetDirectPort.set_text('9100')
        self.rbtnSMBAuthPrompt.set_active(True)

        if xid != 0 and self.parent:
            self.NewPrinterWindow.show_now()
            self.NewPrinterWindow.set_transient_for (self.parent)

        if self.dialog_mode == "printer":
            self._initialisePrinterMode ()
        elif self.dialog_mode == "class":
            self._initialiseClassMode ()
        elif self.dialog_mode == "device":
            self._initialiseDeviceMode ()
        elif self.dialog_mode == "printer_with_uri":
            self._initialisePrinterWithURIMode ()
        elif self.dialog_mode == "ppd":
            self._initialisePPDMode ()
        elif self.dialog_mode == "download_driver":
            self._initialiseDownloadDriverMode ()
            return True
        elif self.dialog_mode == "duplicate":
            self._initialiseDuplicateMode ()

        if xid == 0 and self.parent:
            self.NewPrinterWindow.set_transient_for (parent)

        self.NewPrinterWindow.show()
        self.setNPButtons()
        return True

    def _validInitParameters (self):
        if self.dialog_mode in ['printer_with_uri', 'device', 'ppd', 'duplicate']:
            return self._device_uri is not None
        elif self.dialog_mode == 'download_driver':
            return self.devid != ""
        return True

    def _initialiseClassMode (self):
        self._initialiseWidgetsForMode ("class")
        self.NewPrinterWindow.set_title (_("New Class"))

        self.fillNewClassMembers ()

        # Start on name page
        self.ntbkNewPrinter.set_current_page (self.PAGE_DESCRIBE_PRINTER)

    def _initialisePrinterMode (self):
        self._initialiseWidgetsForMode ("printer")
        self.NewPrinterWindow.set_title (_("New Printer"))

        # Start on devices page (SELECT_DEVICE, not DESCRIBE_PRINTER)
        self.ntbkNewPrinter.set_current_page (self.PAGE_SELECT_DEVICE)
        self.fillDeviceTab ()
        self.rbtnNPFoomatic.set_active (True)
        self.on_rbtnNPFoomatic_toggled (self.rbtnNPFoomatic)

    def _initialiseDeviceMode (self):
        self.NewPrinterWindow.set_title (_("Change Device URI"))
        self.ntbkNewPrinter.set_current_page (self.PAGE_SELECT_DEVICE)
        self.fillDeviceTab (self._device_uri)

    def _initialiseDuplicateMode (self):
        self._initialiseWidgetsForMode ("duplicate")
        if getattr(self, 'discovered_device', None) is not None:
            self.device = self.discovered_device
            if getattr(self.device, 'make_and_model', '') and "driverless" in self.device.make_and_model:
                self.device.driverless = True
            elif "driverless" in self.device.info:
                self.device.driverless = True
        else:
            self._initialiseDeviceFromURI ()

        # Fallback to reconstructing device metadata from the existing PPD
        # so duplicate mode can match drivers as accurately as add printer mode
        if self.orig_ppd and getattr(self, 'device', None):
            if not getattr(self.device, 'id', ''):
                attr = self.orig_ppd.findAttr("1284DeviceID")
                if attr and attr.value:
                    self.device.id = attr.value
                    self.device.id_dict = cupshelpers.parseDeviceID(self.device.id)

            if not getattr(self.device, 'make_and_model', ''):
                attr = self.orig_ppd.findAttr("ModelName")
                if attr and attr.value:
                    self.device.make_and_model = attr.value

            if not getattr(self.device, 'driverless', False):
                # A driverless PPD might have "driverless" in its NickName or ShortNickName
                for attr_name in ("ShortNickName", "NickName", "ModelName"):
                    attr = self.orig_ppd.findAttr(attr_name)
                    if attr and attr.value and "driverless" in attr.value.lower():
                        self.device.driverless = True
                        break

        if self.orig_ppd:
            self.ppd = self.orig_ppd
            self.entNPDriver.set_text (
                _get_driver_name_from_ppd (self.ppd, self.ppds))
            self.entNPDriver.get_style_context().add_class ("readonly")

        self.entNPName.set_text (self._makeDuplicateNameUnique (self._name))

        self.NewPrinterWindow.set_title (_("Duplicate Printer"))
        self.rbtnChangePPDKeepSettings.set_active (True)
        self._initialiseAutoVariables ()
        self.ntbkNewPrinter.set_current_page (self.PAGE_DESCRIBE_PRINTER)

    def _initialisePrinterWithURIMode (self):
        self._initialiseWidgetsForMode ("printer")
        self._initialiseDeviceFromURI ()

        self.NewPrinterWindow.set_title (_("New Printer"))

        self.ntbkNewPrinter.set_current_page (self.PAGE_SELECT_INSTALL_METHOD)
        self.rbtnNPFoomatic.set_active (True)
        self.on_rbtnNPFoomatic_toggled (self.rbtnNPFoomatic)
        self.rbtnChangePPDKeepSettings.set_active (True)

        self._initialiseAutoVariables ()
        self.nextNPTab (step = 0)

    def _initialiseDownloadDriverMode (self):
        self.NewPrinterWindow.set_title (_("Download Printer Driver"))

        self.ntbkNewPrinter.set_current_page (self.PAGE_DOWNLOAD_DRIVER)
        self.nextnptab_rerun = True
        self.nextNPTab (step = 0)

    def _initialisePPDMode (self):
        self._initialiseDeviceFromURI ()

        # Fallback to reconstructing device metadata from the existing PPD
        # so change PPD mode can match drivers as accurately as add printer mode
        if self.orig_ppd and getattr(self, 'device', None):
            if not getattr(self.device, 'id', ''):
                attr = self.orig_ppd.findAttr("1284DeviceID")
                if attr and attr.value:
                    self.device.id = attr.value
                    self.device.id_dict = cupshelpers.parseDeviceID(self.device.id)

            if not getattr(self.device, 'make_and_model', ''):
                for attr_name in ("ModelName", "ShortNickName", "NickName"):
                    attr = self.orig_ppd.findAttr(attr_name)
                    if attr and attr.value:
                        self.device.make_and_model = attr.value
                        break

            if not getattr(self.device, 'driverless', False):
                for attr_name in ("ShortNickName", "NickName", "ModelName"):
                    attr = self.orig_ppd.findAttr(attr_name)
                    if attr and attr.value and "driverless" in attr.value.lower():
                        self.device.driverless = True
                        break

        self.NewPrinterWindow.set_title (_("Change Driver"))

        # We'll need to know the Device ID for this device.
        if not self.devid:
            scheme = str (self._device_uri.split (":", 1)[0])
            schemes = [scheme]
            if scheme in ["socket", "lpd", "ipp"]:
                schemes.extend (["snmp", "dnssd"])
            self.fetchDevices_conn = asyncconn.Connection ()
            self.fetchDevices_conn._begin_operation (_("fetching device list"))
            cupshelpers.getDevices (self.fetchDevices_conn,
                                    include_schemes=schemes,
                                    reply_handler=self.change_ppd_got_devs,
                                    error_handler=self.change_ppd_got_devs)

        self.ntbkNewPrinter.set_current_page (self.PAGE_SELECT_INSTALL_METHOD)
        self.rbtnNPFoomatic.set_active (True)
        self.on_rbtnNPFoomatic_toggled (self.rbtnNPFoomatic)
        self.rbtnChangePPDKeepSettings.set_active (True)

        self._initialiseAutoVariables ()

    def _initialiseWidgetsForMode (self, mode_name):
        if mode_name == "duplicate":
            self.entNPName.set_text ('')
            self.isSharedCbx.set_active (self._is_shared)
            self.entNPLocation.set_text (self._location)
            self.entNPDescription.set_text (self._description)
            self.entNPDriver.set_text ('')
            self.entSMBURI.set_text ('')
            self.entSMBUsername.set_text ('')
            self.entSMBPassword.set_text ('')
        else:
            self.entNPName.set_text (self.makeNameUnique (mode_name))
            self.isSharedCbx.set_active (self.isShared)
            for widget in [self.entNPLocation,
                           self.entNPDescription, self.entNPDriver,
                           self.entSMBURI, self.entSMBUsername,
                           self.entSMBPassword]:
                widget.set_text ('')
        self.entNPName.grab_focus ()

    def _initialiseDeviceFromURI (self, device_dict=None):
        if device_dict is None:
            device_dict = { }
        self.device = cupshelpers.Device (self._device_uri, **device_dict)

    def _initialiseAutoVariables (self):
        self.auto_make = ""
        self.auto_model = ""
        self.auto_driver = None

    def _getSuggestedPrinterName (self):
        name = None
        try:
            if (self.device.id and
                not self.device.type in ("socket", "lpd", "ipp",
                                          "http", "https", "bluetooth")):
                name = "%s %s" % (self.device.id_dict["MFG"],
                                   self.device.id_dict["MDL"])
        except:
            nonfatalException ()

        try:
            if name is None and isinstance (self.ppd, cups.PPD):
                mname = self.ppd.findAttr ("modelName").value
                make, model = cupshelpers.ppds.ppdMakeModelSplit (mname)
                if make and model:
                    name = "%s %s" % (make, model)
                elif make or model:
                    name = "%s%s" % (make, model)
        except:
            nonfatalException ()

        return name

    def change_ppd_got_devs (self, conn, result):
        self.fetchDevices_conn._end_operation ()
        self.fetchDevices_conn.destroy ()
        self.fetchDevices_conn = None
        if isinstance (result, Exception):
            current_devices = {}
        else:
            current_devices = result

        devid = None
        mm = None
        if self.devid != "":
            devid = self.devid
        else:
            device = current_devices.get (self.device.uri)
            if device:
                devid = device.id
                mm = device.make_and_model
                self.device = device

        # We'll also need the list of PPDs
        self.ntbkNewPrinter.set_current_page (self.PAGE_SELECT_INSTALL_METHOD)
        self.nextNPTab(step = 0)

    def on_ppdsloader_finished_next (self, ppdsloader):
        """
        This method is called when the PPDs loader has finished
        loading PPDs in preparation for the next screen the user will
        see, having clicked 'Forward'.  We are creating a new queue,
        and dialog_mode is one of the printer creation modes.
        """

        try:
            self._getPPDs_reply (ppdsloader)
            if not self.ppds:
                self._set_driver_ppd_loading(False)
                self.setNPButtons()
                return

            if ppdsloader._jockey_has_answered:
                self.searchedfordriverpackages = True

            debugprint ("Loaded PPDs this time; try nextNPTab again...")
            self.nextnptab_rerun = True
            if self.ntbkNewPrinter.get_current_page () in (self.PAGE_DESCRIBE_PRINTER,
                                                           self.PAGE_SELECT_INSTALL_METHOD):
                self.ntbkNewPrinter.set_current_page (self.PAGE_SELECT_INSTALL_METHOD)
                self.nextNPTab (step = 0)
            else:
                self.nextNPTab ()
            self._set_driver_ppd_loading(False)
        finally:
            self._set_wizard_busy(False)

    # get PPDs

    def _getPPDs_reply (self, ppdsloader):
        exc = ppdsloader.get_error ()
        if exc:
            ppdsloader.destroy ()
            try:
                raise exc
            except cups.IPPError as e:
                (e, m) = e.args
                self.show_IPP_Error (e, m)
                return

        ppds = ppdsloader.get_ppds ()
        if hasattr (ppdsloader, 'get_driverless_ppds'):
            self.driverless_ppds = ppdsloader.get_driverless_ppds () or {}
        if ppds:
            self.ppds = ppds
            if getattr(self, '_cached_driverless_ppd', None) and getattr(self, '_cached_driverless_ppd_name', None):
                self._add_validated_driverless_ppd_to_catalog(
                    self._cached_driverless_ppd_name)
            self.ppdsmatch_result = ppdsloader.get_ppdsmatch_result ()
            if ppdsloader._jockey_has_answered:
                self.installed_driver_files = ppdsloader.get_installed_files ()
        else:
            self.ppds = None
            self.ppdsmatch_result = None

        ppdsloader.destroy ()
        self.ppdsloader = None

    # Class members

    def fillNewClassMembers(self):
        model = self.tvNCMembers.get_model()
        model.clear()
        model = self.tvNCNotMembers.get_model()
        model.clear()
        try:
            self.printers = cupshelpers.getPrinters (self.cups)
        except cups.IPPError:
            self.printers = {}

        for printer in self.printers.keys():
            if not self.printers[printer].type & cups.CUPS_PRINTER_CLASS:
                model.append((printer,))

    def on_btnNCAddMember_clicked(self, button):
        moveClassMembers(self.tvNCNotMembers, self.tvNCMembers)
        self.btnNPApply.set_sensitive(
            bool(getCurrentClassMembers(self.tvNCMembers)))
        button.set_sensitive(False)

    def on_btnNCDelMember_clicked(self, button):
        moveClassMembers(self.tvNCMembers, self.tvNCNotMembers)
        self.btnNPApply.set_sensitive(
            bool(getCurrentClassMembers(self.tvNCMembers)))
        button.set_sensitive(False)

    def on_tvNCMembers_cursor_changed(self, widget):
        selection = widget.get_selection()
        if selection is None:
            return

        model_from, rows = selection.get_selected_rows()
        self.btnNCDelMember.set_sensitive(rows != [])

    def on_tvNCNotMembers_cursor_changed(self, widget):
        selection = widget.get_selection()
        if selection is None:
            return

        model_from, rows = selection.get_selected_rows()
        self.btnNCAddMember.set_sensitive(rows != [])

    # Navigation buttons

    def on_NPCancel(self, widget, event=None):
        self._cancelled = True
        if getattr(self, 'cups', None) is not None:
            try:
                self.cups.cancel()
            except (AttributeError, RuntimeError):
                pass

        if getattr(self, '_driver_ppd_loading', False):
            if self.ppdsloader:
                self.ppdsloader.destroy ()
                self.ppdsloader = None
            self._set_driver_ppd_loading(False)

        if self.fetchDevices_conn:
            self.fetchDevices_conn.destroy ()
            self.fetchDevices_conn = None

        if self.ppdsloader:
            self.ppdsloader.destroy ()
            self.ppdsloader = None

        if self.printer_finder:
            self.printer_finder.cancel ()
            self.printer_finder = None

        self._set_wizard_busy(False)
        self.NewPrinterWindow.hide()
        if getattr(self, 'opreq', None) is not None:
            for handler in self.opreq_handlers:
                self.opreq.disconnect (handler)

            self.opreq_handlers = None
            self.opreq.cancel ()
            self.opreq = None

        self.device = None
        self.printers = {}
        self.emit ('dialog-canceled')
        return True

    def on_btnNPBack_clicked(self, widget):
        if getattr(self, '_blocking_operation_in_flight', False):
            self._op_abandoned = True
            self._async_op_serial = getattr(self, '_async_op_serial', 0) + 1
            if getattr(self, 'cups', None) is not None:
                try:
                    self.cups.cancel()
                except (AttributeError, RuntimeError):
                    pass

        if getattr(self, '_driver_ppd_loading', False) or self.ppdsloader:
            if self.ppdsloader:
                self.ppdsloader.destroy ()
                self.ppdsloader = None
            self._set_driver_ppd_loading(False)
            self._set_wizard_busy(False)
        self.nextNPTab(-1)

    def on_btnNPForward_clicked(self, widget):
        self.nextNPTab()

    def on_btnNPChooseDriver_clicked(self, widget):
        self.duplicate_driver_selection = self.dialog_mode == "duplicate"
        if not (self.duplicate_driver_selection and
            getattr(self.device, 'driverless', False)):
            self.device.driverless = False
        self.exactdrivermatch = False
        self.searchedfordriverpackages = True
        self._set_driver_ppd_loading(True)
        self.rbtnNPFoomatic.set_active(True)
        self.on_rbtnNPFoomatic_toggled(self.rbtnNPFoomatic)
        self.ntbkNewPrinter.set_current_page(self.PAGE_SELECT_INSTALL_METHOD)
        self.nextNPTab(step=0)
        if self.ppds is not None and self.ppdsloader is None:
            self._set_driver_ppd_loading(False)

    def _set_driver_ppd_loading(self, loading):
        if loading:
            if getattr(self, '_driver_ppd_loading', False):
                return
            if not self._ensure_driver_selection_spinner():
                return
            self._driver_ppd_loading = True
            self._driver_selection_stack.set_visible_child_name("loading")
            self._driver_selection_spinner.start ()
            self.ntbkPPDSource.set_sensitive(False)
        elif getattr(self, '_driver_ppd_loading', False):
            self._driver_ppd_loading = False
            self._driver_selection_spinner.stop ()
            self._driver_selection_stack.set_visible_child_name("content")
            self.ntbkPPDSource.set_sensitive(True)

    def _ensure_driver_selection_spinner(self):
        if getattr(self, '_driver_selection_stack', None) is not None:
            return True

        makes_view = getattr(self, 'tvNPMakes', None)
        if makes_view is None:
            return False
        makes_scroll = makes_view.get_parent()
        makes_box = makes_scroll.get_parent() if makes_scroll else None
        if not isinstance(makes_scroll, Gtk.Widget) or \
                not isinstance(makes_box, Gtk.Widget):
            return False

        stack = Gtk.Stack()
        stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        stack.set_homogeneous(True)
        makes_box.remove(makes_scroll)
        stack.add_named(makes_scroll, "content")

        loading_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        loading_box.set_halign(Gtk.Align.CENTER)
        loading_box.set_valign(Gtk.Align.CENTER)
        loading_box.set_vexpand(True)
        loading_box.set_hexpand(True)

        spinner = VectorSpinner(size=48)
        spinner.set_halign(Gtk.Align.CENTER)
        label = Gtk.Label(label=_("Loading printer drivers..."))
        label.set_halign(Gtk.Align.CENTER)
        loading_box.pack_start(spinner, False, False, 0)
        loading_box.pack_start(label, False, False, 0)
        stack.add_named(loading_box, "loading")

        makes_box.pack_start(stack, True, True, 0)
        stack.show_all()
        stack.set_visible_child_name("content")
        self._driver_selection_stack = stack
        self._driver_selection_spinner = spinner
        return True

    def installdriverpackage (self, driver):
        install_info = self._getDriverInstallationInfo (driver)
        if not install_info:
            return False

        name = install_info['name']
        repo = install_info['repo']
        keyid = install_info['keyid']

        fmt = _("Installing driver %s") % name
        self._installdialog = Gtk.MessageDialog (parent=self.NewPrinterWindow,
                                                 modal=True, destroy_with_parent=True,
                                                 type=Gtk.MessageType.INFO,
                                                 buttons=Gtk.ButtonsType.CANCEL,
                                                 text=fmt)

        self._installdialog.format_secondary_text (_("Installing ..."))
        # Add a progress bar to the message box
        dialogarea = self._installdialog.get_message_area()
        pbar = Gtk.ProgressBar()
        dialogarea.add(pbar)
        pbar.show()

        # Save a reference to the progress bar in the dialog, so that
        # we can easily reference it from do_installdriverpackage()
        self._installdialog._progress_bar = pbar

        self._installdialog.connect ("response", self._installdialog_response)
        self._installdialog.show_all ()

        # Perform the actual installation of the printer driver
        ret = self.do_installdriverpackage (name, repo, keyid)

        if self._installdialog:
            self._installdialog.hide ()
            self._installdialog.destroy ()
            self._installdialog = None

        return ret

    def do_installdriverpackage(self, name, repo, keyid):
        debugprint('Installing driver: %s; Repo: %s; Key ID: %s' %
                   (repr (name),
                    repr (repo),
                    repr (keyid)))

        # Do the installation with a command line helper script
        new_environ = os.environ.copy()
        new_environ['LC_ALL'] = "C"
        if keyid:
            args = ["install-printerdriver", name, repo, keyid]
        else:
            args = ["install-printerdriver", name, repo]
        debugprint ("Running command: " + repr(args))
        ret = True
        try:
            self.p = subprocess.Popen (args, env=new_environ, close_fds=True,
                                       stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE)

            # Use a nested main loop and IO watch for event-driven async I/O
            loop = GLib.MainLoop()
            pbar = self._installdialog._progress_bar

            # Make stdout non-blocking
            import fcntl
            flags = fcntl.fcntl(self.p.stdout.fileno(), fcntl.F_GETFL)
            fcntl.fcntl(self.p.stdout.fileno(), fcntl.F_SETFL, flags | os.O_NONBLOCK)

            done_received = False
            child_exited = False
            eof_reached = False
            io_error = False
            exit_status = -1

            def check_done():
                if child_exited and (eof_reached or io_error):
                    loop.quit()

            def process_line(line):
                nonlocal done_received
                line = line.strip()
                if not line:
                    return
                if line == b"done":
                    done_received = True
                elif line.startswith(b"P"):
                    try:
                        percentage = float(line[1:])
                        if percentage >= 0:
                            pbar.set_fraction(percentage/100)
                        else:
                            pbar.set_pulse_step(-percentage/100)
                            pbar.pulse()
                    except:
                        pass
                else:
                    self.installed_driver_files.append(line.decode("utf-8", errors="replace"))

            buffer = b""
            def on_stdout_ready(source, condition):
                nonlocal buffer, eof_reached, io_error
                import os as _os
                fd = source if isinstance(source, int) else source.fileno()

                while True:
                    try:
                        data = _os.read(fd, 4096)
                        if not data:
                            eof_reached = True
                            break
                        buffer += data
                        while b"\n" in buffer:
                            line, buffer = buffer.split(b"\n", 1)
                            process_line(line)
                    except BlockingIOError:
                        break
                    except Exception as e:
                        debugprint("Unexpected IO error reading from subprocess: %s" % e)
                        io_error = True
                        break

                if condition & GLib.IOCondition.ERR:
                    debugprint("GLib.IOCondition.ERR received on subprocess stdout")
                    io_error = True

                if eof_reached or io_error or (condition & GLib.IOCondition.HUP):
                    if buffer:
                        process_line(buffer)
                        buffer = b""
                    if condition & GLib.IOCondition.HUP:
                        eof_reached = True
                    check_done()
                    return False
                return True

            def on_child_exit(pid, status):
                nonlocal child_exited, exit_status
                child_exited = True
                exit_status = status
                check_done()

            watch_id = GLib.io_add_watch(self.p.stdout,
                                         GLib.PRIORITY_DEFAULT,
                                         GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
                                         on_stdout_ready)
            child_watch_id = GLib.child_watch_add(self.p.pid, on_child_exit)

            # Block here, processing UI events and I/O until both EOF and child exit occur
            loop.run()

            # Convert exit status to return code. waitpid returns a 16-bit status.
            import os as _os
            returncode = _os.waitstatus_to_exitcode(exit_status) if hasattr(_os, 'waitstatus_to_exitcode') else (exit_status >> 8)
            if returncode != 0 and not done_received:
                ret = False
            if io_error:
                ret = False

        except Exception as e:
            debugprint("Error in do_installdriverpackage: %s" % e)
            ret = False

        if not ret:
            self.installed_driver_files = []

        return ret

    def _getDriverInstallationInfo (self, driver):
        pkgs = driver.get('packages', {})
        arches = list(pkgs.keys())
        if len(arches) == 0:
            debugprint('No packages for driver')
            return None
        if len(arches) > 1:
            debugprint('Returned more than one matching architecture, please report this as a bug: %s' % repr (arches))
            return None

        pkgs = pkgs[arches[0]]

        if len(pkgs) != 1:
            debugprint('Returned more than one package, this is currently not handled')
            return None
        pkg = list(pkgs.keys())[0]

        name = ''
        if pkg.endswith('.deb'):
            name = pkg.split('_')[0]
        elif pkg.endswith('.rpm'):
            name = '-'.join(pkg.split('-')[0:-2])
        else:
            raise ValueError('Unknown package type: ' + pkg)

        # require signature for binary packages; architecture
        # independent packages are usually PPDs, which we trust enough
        keyid = None
        if 'fingerprint' not in pkgs[pkg]:
            if config.DOWNLOADABLE_PKG_ONLYSIGNED and arches[0] not in ['all', 'noarch']:
                debugprint('Not installing driver as it does not have a GPG fingerprint URL')
                return None
        else:
            keyid = download_gpg_fingerprint(pkgs[pkg]['fingerprint'])
            if config.DOWNLOADABLE_PKG_ONLYSIGNED and arches[0] not in ['all', 'noarch'] and not keyid:
                debugprint('Not installing driver as it does not have a valid GPG fingerprint')
                return None


        repo = pkgs[pkg].get('repositories', {}).get(self.packageinstaller)
        if not repo:
            debugprint('Local package system %s not found in %s' %
                       (self.packageinstaller,
                        repr (pkgs[pkg].get('repositories', {}))))
            return None

        # All good: return necessary information to install the driver
        return { 'name': name, 'repo': repo, 'keyid': keyid }

    def _installdialog_response (self, dialog, response):
        self.p.terminate ()

    def nextNPTab(self, step=1):
        page_nr = self.ntbkNewPrinter.get_current_page()
        debugprint ("Next clicked on page %d" % page_nr)

        keep_going = True
        duplicate_uses_original_ppd = (
            self.dialog_mode == "duplicate" and
            not getattr(self, 'duplicate_driver_selection', False) and
            getattr(self, 'orig_ppd', None) is not None)
        if (self.dialog_mode == "printer" or
              self.dialog_mode == "printer_with_uri" or
              self.dialog_mode == "ppd" or
              self.dialog_mode == "download_driver" or
              (self.dialog_mode == "duplicate" and
               not duplicate_uses_original_ppd)):
            install_result = self._handlePrinterInstallationMode (step)
            if install_result == self.INSTALL_RESULT_OPS_PENDING:
                # Do not continue if the installation process says so
                # (e.g. waiting for a CUPS to return a list of PPDs)
                keep_going = False

        if not keep_going or getattr(self, '_op_abandoned', False):
            if getattr(self, '_op_abandoned', False):
                self._op_abandoned = False
                debugprint ('Interrupting execution of nextNPTab(): Operation abandoned')
            else:
                debugprint ('Interrupting execution of nextNPTab(): Operations pending')
                self.btnNPForward.set_sensitive (False)
            return

        order = self._getPagesOrderForDialogMode ()
        try:
            curr_idx = order.index(page_nr)
        except ValueError:
            curr_idx = 0
        if curr_idx + step < 0 or curr_idx + step >= len(order):
            return
        next_page_nr = order[curr_idx + step]

        # fill Installable Options tab
        fetch_ppd = False
        try:
            if order.index (self.PAGE_APPLY) > -1:
                # There is a copy settings page in this set
                fetch_ppd = next_page_nr == self.PAGE_APPLY and step >= 0
        except ValueError:
            fetch_ppd = next_page_nr == self.PAGE_INSTALLABLE_OPTIONS and step >= 0

        debugprint ("Will fetch ppd? %d" % fetch_ppd)
        if fetch_ppd:
            if not (self.dialog_mode == "duplicate" and
                    not self.duplicate_driver_selection):
                self.ppd = self.getNPPPD()
            self.installable_options = False
            if self.ppd is None:
                if getattr(self.device, 'driverless', False):
                    debugprint("Driverless PPD failed; falling back to legacy driver search")
                    self.device.driverless = False
                    self.device._driverless_failed = True
                    self.searchedfordriverpackages = True
                    self.exactdrivermatch = False
                    self._remove_driverless_ppd_from_catalog(self.device.uri)
                    self.nextnptab_rerun = False
                    result = self._handlePrinterInstallationMode(step)
                    if result == self.INSTALL_RESULT_OPS_PENDING:
                        self.btnNPForward.set_sensitive(False)
                        return
                return

            # Prepare Installable Options screen.
            if isinstance(self.ppd, cups.PPD):
                self.fillNPInstallableOptions()
            else:
                # Put a label there explaining why the page is empty.
                ppd = self.ppd
                self.ppd = None
                self.fillNPInstallableOptions()
                self.ppd = ppd

            if not self.installable_options:
                if next_page_nr == self.PAGE_INSTALLABLE_OPTIONS:
                    # step over if empty
                    if (self.dialog_mode == "duplicate" and
                            not getattr(self, 'duplicate_driver_selection', False)):
                        next_page_nr = self.PAGE_DESCRIBE_PRINTER
                    else:
                        next_page_nr = order[order.index(next_page_nr)+1]

        # Step over empty Installable Options tab when moving backwards.
        if next_page_nr == self.PAGE_INSTALLABLE_OPTIONS and \
                not self.installable_options and step < 0:
            next_page_nr = order[order.index(next_page_nr)-1]

        debugprint ("Will advance to page %d" % next_page_nr)
        if step >= 0 and next_page_nr == self.PAGE_DOWNLOAD_DRIVER: # About to show downloadable drivers
            self.fillDownloadableDrivers ()

        if step >= 0 and next_page_nr == self.PAGE_DESCRIBE_PRINTER: # About to choose a name.
            # Suggest an appropriate name.
            descr = None
            name = self._getSuggestedPrinterName ()

            if name:
                descr = name
            else:
                name = 'printer'

            if self.dialog_mode != "duplicate":
                name = self.makeNameUnique (name)
                self.entNPName.set_text (name)

                if descr:
                    self.entNPDescription.set_text (descr)

            # Set the read-only driver field.
            driver_name = _get_driver_name_from_ppd(self.ppd, self.ppds)
            self.entNPDriver.set_text(driver_name)
            self.entNPDriver.get_style_context().add_class("readonly")

        self.ntbkNewPrinter.set_current_page(next_page_nr)

        self.setNPButtons()


    def _getPagesOrderForDialogMode (self):
        order = []
        if self.dialog_mode == "duplicate":
            if getattr(self, 'duplicate_driver_selection', False):
                order = [
                    self.PAGE_SELECT_INSTALL_METHOD,
                    self.PAGE_CHOOSE_DRIVER_FROM_DB,
                    self.PAGE_INSTALLABLE_OPTIONS,
                    self.PAGE_DESCRIBE_PRINTER
                ]
            else:
                order = [
                    self.PAGE_DESCRIBE_PRINTER,
                    self.PAGE_INSTALLABLE_OPTIONS
                ]
        elif self.dialog_mode == "class":
            order = [
                self.PAGE_DESCRIBE_PRINTER,
                self.PAGE_CHOOSE_CLASS_MEMBERS,
                self.PAGE_APPLY,
            ]
        elif self.dialog_mode == "download_driver":
            order = [
                self.PAGE_DOWNLOAD_DRIVER
            ]
        elif self.dialog_mode == "printer":
            if self.remotecupsqueue:
                order = [
                    self.PAGE_SELECT_DEVICE,
                    self.PAGE_DESCRIBE_PRINTER
                ]
            elif (self.founddownloadabledrivers and
                  not self.rbtnNPDownloadableDriverSearch.get_active()):
                if self.exactdrivermatch:
                    order = [
                        self.PAGE_SELECT_DEVICE,
                        self.PAGE_DOWNLOAD_DRIVER,
                        self.PAGE_INSTALLABLE_OPTIONS,
                        self.PAGE_DESCRIBE_PRINTER
                    ]
                else:
                    order = [
                        self.PAGE_SELECT_DEVICE,
                        self.PAGE_DOWNLOAD_DRIVER,
                        self.PAGE_SELECT_INSTALL_METHOD,
                        self.PAGE_CHOOSE_DRIVER_FROM_DB,
                        self.PAGE_INSTALLABLE_OPTIONS,
                        self.PAGE_DESCRIBE_PRINTER
                    ]
            elif (self.exactdrivermatch and
                  not self.rbtnNPDownloadableDriverSearch.get_active()):
                order = [
                    self.PAGE_SELECT_DEVICE,
                    self.PAGE_INSTALLABLE_OPTIONS,
                    self.PAGE_DESCRIBE_PRINTER
                ]
            elif self.rbtnNPFoomatic.get_active():
                order = [
                    self.PAGE_SELECT_DEVICE,
                    self.PAGE_SELECT_INSTALL_METHOD,
                    self.PAGE_CHOOSE_DRIVER_FROM_DB,
                    self.PAGE_INSTALLABLE_OPTIONS,
                    self.PAGE_DESCRIBE_PRINTER
                ]
            elif self.rbtnNPPPD.get_active():
                order = [
                    self.PAGE_SELECT_DEVICE,
                    self.PAGE_SELECT_INSTALL_METHOD,
                    self.PAGE_INSTALLABLE_OPTIONS,
                    self.PAGE_DESCRIBE_PRINTER
                ]
            else:
                # Downloadable driver
                order = [
                    self.PAGE_SELECT_DEVICE,
                    self.PAGE_SELECT_INSTALL_METHOD,
                    self.PAGE_DOWNLOAD_DRIVER,
                    self.PAGE_INSTALLABLE_OPTIONS,
                    self.PAGE_DESCRIBE_PRINTER
                ]
        elif self.dialog_mode == "ppd":
            if self.rbtnNPFoomatic.get_active():
                order = [
                    self.PAGE_SELECT_INSTALL_METHOD,
                    self.PAGE_CHOOSE_DRIVER_FROM_DB,
                    self.PAGE_APPLY,
                    self.PAGE_INSTALLABLE_OPTIONS
                ]
            elif self.rbtnNPPPD.get_active():
                order = [
                    self.PAGE_SELECT_INSTALL_METHOD,
                    self.PAGE_APPLY,
                    self.PAGE_INSTALLABLE_OPTIONS
                ]
            else:
                # Downloadable driver
                order = [
                    self.PAGE_SELECT_INSTALL_METHOD,
                    self.PAGE_DOWNLOAD_DRIVER,
                    self.PAGE_APPLY,
                    self.PAGE_INSTALLABLE_OPTIONS
                ]
        elif self.dialog_mode == "device":
            order = [
                self.PAGE_SELECT_DEVICE,
            ]
        else: # dialog_mode == "printer-from-uri"
            if self.remotecupsqueue:
                order = [
                    self.PAGE_DESCRIBE_PRINTER,
                ]
            elif (self.founddownloadabledrivers and
                  not self.rbtnNPDownloadableDriverSearch.get_active()):
                if self.exactdrivermatch:
                    order = [
                        self.PAGE_DOWNLOAD_DRIVER,
                        self.PAGE_INSTALLABLE_OPTIONS,
                        self.PAGE_DESCRIBE_PRINTER
                    ]
                else:
                    order = [
                        self.PAGE_DOWNLOAD_DRIVER,
                        self.PAGE_SELECT_INSTALL_METHOD,
                        self.PAGE_CHOOSE_DRIVER_FROM_DB,
                        self.PAGE_INSTALLABLE_OPTIONS,
                        self.PAGE_DESCRIBE_PRINTER
                    ]
            elif (self.exactdrivermatch and
                  not self.rbtnNPDownloadableDriverSearch.get_active()):
                order = [
                    self.PAGE_INSTALLABLE_OPTIONS,
                    self.PAGE_DESCRIBE_PRINTER
                ]
            elif self.rbtnNPFoomatic.get_active():
                order = [
                    self.PAGE_SELECT_INSTALL_METHOD,
                    self.PAGE_CHOOSE_DRIVER_FROM_DB,
                    self.PAGE_INSTALLABLE_OPTIONS,
                    self.PAGE_DESCRIBE_PRINTER
                ]
            elif self.rbtnNPPPD.get_active():
                order = [
                    self.PAGE_SELECT_INSTALL_METHOD,
                    self.PAGE_INSTALLABLE_OPTIONS,
                    self.PAGE_DESCRIBE_PRINTER
                ]
            else:
                # Downloadable driver
                order = [
                    self.PAGE_SELECT_INSTALL_METHOD,
                    self.PAGE_DOWNLOAD_DRIVER,
                    self.PAGE_INSTALLABLE_OPTIONS,
                    self.PAGE_DESCRIBE_PRINTER
                ]
        return order

    def _handlePrinterInstallationMode (self, step):
        busy (self.NewPrinterWindow)

        page_nr = self.ntbkNewPrinter.get_current_page ()
        page_nr = self.ntbkNewPrinter.get_current_page ()

        # Let's assume everything will be completed by default
        result = self.INSTALL_RESULT_DONE

        if (((page_nr == self.PAGE_SELECT_DEVICE or
              page_nr == self.PAGE_DOWNLOAD_DRIVER) and step > 0) or
            ((page_nr == self.PAGE_SELECT_INSTALL_METHOD or
              page_nr == self.PAGE_DOWNLOAD_DRIVER) and step == 0)):
            # The function below will return INSTALL_RESULT_OPS_PENDING
            # if, for some reason, it spawns an asynchronous operation
            # and needs to wait for its results before continuing.
            result = self._handlePrinterInstallationStage (page_nr, step)

        if page_nr == self.PAGE_CHOOSE_DRIVER_FROM_DB:
            if not self.device.id:
                # Choose an appropriate name when no Device ID
                # is available, based on the model the user has
                # selected.
                try:
                    selection = self.tvNPModels.get_selection ()
                    model, iter = selection.get_selected ()
                    if iter is not None:
                        name = model.get(iter, 0)[0]
                        name = self.makeNameUnique (name)
                        self.entNPName.set_text (name)
                except:
                    nonfatalException ()

        ready (self.NewPrinterWindow)
        return result

    def _handlePrinterInstallationStage (self, page_nr, step):
        if getattr(self.device, '_disabled_ipp_usb', None) is True:
            real_dev = self._enable_and_resolve_disabled_ipp_usb_device()
            if not real_dev:
                return self.INSTALL_RESULT_OPS_PENDING
            self.device = real_dev

        if self.dialog_mode != "download_driver":
            uri = self.device.uri
            if uri and uri.startswith ("smb"):
                # User has selected an smb device
                uri = SMBURI (uri=uri[6:]).sanitize_uri ()
                self._installSMBBackendIfNeeded ()

        if page_nr == self.PAGE_SELECT_DEVICE or page_nr == self.PAGE_SELECT_INSTALL_METHOD:
            self._selectDeviceForInstallation (uri)
        elif page_nr == self.PAGE_DOWNLOAD_DRIVER and self.nextnptab_rerun == False:
            self._handleDriverInstallation ()

        devid = None
        if not self.remotecupsqueue or self.dialog_mode == "ppd":
            if self.dialog_mode != "download_driver":
                devid = self.device.id # ID of selected device
            if not devid:
                devid = self.devid # ID supplied at init()
            if not devid:
                devid = None

            if self.ppds is None and self.dialog_mode != "download_driver":
                self._loadPPDsForDevice (devid, uri)
                # _loadPPDsForDevice () is an asynchronous operation, so
                # let the caller know that it can't continue for now.
                return self.INSTALL_RESULT_OPS_PENDING

        self.nextnptab_rerun = False
        if page_nr == self.PAGE_SELECT_DEVICE or page_nr == self.PAGE_SELECT_INSTALL_METHOD:
            self._installHPScannerFilesIfNeeded ()

        return self._installPrinterFromDeviceID (devid, page_nr, step)

    def _installSMBBackendIfNeeded (self):
        # Does the backend need to be installed?
        if (self.nextnptab_rerun == False and not self.searchedfordriverpackages and
               (self._host == 'localhost' or self._host[0] == '/') and
               not os.access ("/usr/lib/cups/backend/smb", os.F_OK)):
            debugprint ("No smb backend so attempting install")
            try:
                pk = installpackage.PackageKit ()
                # The following call means a blocking, synchronous, D-Bus call
                pk.InstallPackageName (0, 0, "samba-client")
            except:
                nonfatalException ()

    def _selectDeviceForInstallation (self, uri):
        self._initialiseAutoVariables ()
        self.device.uri = self.getDeviceURI ()

        # Cancel the printer finder now as the user has
        # already selected their device.
        if self.fetchDevices_conn:
            self.fetchDevices_conn.destroy ()
            self.fetchDevices_conn = None
        if self.printer_finder:
            self.printer_finder.cancel ()
            self.printer_finder = None

        if (not self.device.id and
            self.device.type in ["socket", "lpd", "ipp"] and
            not getattr(self.device, 'driverless', False)):
            # This is a network printer whose model we don't yet know.
            # Try to discover it.
            self.getNetworkPrinterMakeModel ()

        # Try to access the PPD, in this case our detected IPP
        # printer is a queue on a remote CUPS server which is
        # not automatically set up on our local CUPS server
        # (for example DNS-SD broadcasted queue from Mac OS X)
        self.remotecupsqueue = None
        res = re.search (r"ipp://(\S+?)(:\d+|)/printers/(\S+)", uri)
        if res:
            resg = res.groups()
            if len (resg[1]) > 0:
                port = int (resg[1][1:])
            else:
                port = 631
            try:
                debugprint('Download ppd file from remote server')
                conn = http.client.HTTPConnection(resg[0], port)
                conn.request("GET", "/printers/%s.ppd" % resg[2])
                resp = conn.getresponse()
                if resp.status == 200:
                    self.remotecupsqueue = resg[2]

                ppdcontent = resp.read()

                with tempfile.NamedTemporaryFile () as tmpf:
                    tmpf.write(ppdcontent)
                    tmpf.flush()
                    try:
                        ppd = cups.PPD(tmpf.name)
                    except (cups.IPPError, RuntimeError):
                        raise IOError("Server's ppd file is corrupted.")
            except:
                pass

            # We also want to fetch the printer-info and
            # printer-location attributes, to pre-fill those
            # fields for this new queue.
            try:
                encryption = cups.HTTP_ENCRYPT_IF_REQUESTED
                c = cups.Connection (host=resg[0],
                                     port=port,
                                     encryption=encryption)

                r = ['printer-info', 'printer-location']
                attrs = c.getPrinterAttributes (uri=uri,
                                                requested_attributes=r)
                info = attrs.get ('printer-info', '')
                location = attrs.get ('printer-location', '')
                if len (info) > 0:
                    self.entNPDescription.set_text (info)
                if len (location) > 0:
                    self.device.location = location
            except RuntimeError:
                pass
            except:
                nonfatalException ()
        elif ((uri.startswith ("dnssd:") or uri.startswith("mdns:")) and
                uri.find ("/cups") != -1 and self.device.info):
            # Remote CUPS queue discovered by "dnssd" CUPS backend
            self.remotecupsqueue = self.device.info

    def _handleDriverInstallation (self):
        # Install package of the driver found on OpenPrinting
        treeview = self.tvNPDownloadableDrivers
        model, iter = treeview.get_selection ().get_selected ()
        driver = None
        if iter is not None:
            driver = model.get_value (iter, 1)
        if driver is None or driver == 0 or 'packages' not in driver:
            return

        # Find the package name, repository, and fingerprint
        # and install the package
        result = self.installdriverpackage (driver)
        if not result or len(self.installed_driver_files) == 0:
          return

        # We actually installed a package, delete the
        # PPD list to get it regenerated
        self.ppds = None

        if (self.dialog_mode != "download_driver" and
              (not self.device.id and
              (not self.device.make_and_model or self.device.make_and_model == "Unknown") and
              self.downloadable_driver_for_printer)):
            self.device.make_and_model = self.downloadable_driver_for_printer

    def _installHPScannerFilesIfNeeded (self):
        if (hasattr (self.device, 'hp_scannable') and self.device.hp_scannable and
                not os.access ("/etc/sane.d/dll.d/hpaio", os.R_OK) and
                not os.access ("/etc/sane.d/dll.d/hplip", os.R_OK)):
            debugprint ("No HPLIP sane backend so "
                        "attempting install")
            try:
                pk = installpackage.PackageKit ()
                # The following call means a blocking, synchronous, D-Bus call
                pk.InstallPackageName (0, 0, "libsane-hpaio")
            except:
                pass

    def _loadPPDsForDevice (self, devid, uri):
        debugprint ("nextNPTab: need PPDs loaded")
        self._set_wizard_busy(True, _("Searching for drivers"))
        p = ppdsloader.PPDsLoader (device_id=devid,
                                   device_uri=uri,
                                   parent=self.NewPrinterWindow,
                                   host=self._host,
                                   encryption=self._encryption)
        self.ppdsloader = p
        p.connect ('finished',self.on_ppdsloader_finished_next)
        p.run ()
    def _validateDriverlessPPD(self, ppdname):
        cached = getattr(self, '_cached_driverless_ppd', None)
        cached_name = getattr(self, '_cached_driverless_ppd_name', None)
        if cached is not None and cached_name:
            if cached_name == ppdname or cached_name.rstrip('/') == ppdname.rstrip('/'):
                return cached

        self.cups._begin_operation(_("validating driverless PPD"))
        try:
            f = self._run_blocking(self.cups.getServerPPD, ppdname,
                                   spinner_text=_("Searching for drivers"),
                                   cancelable=True)

            if getattr(self, '_cancelled', False) or getattr(self, '_op_abandoned', False) or getattr(self, 'device', None) is None:
                if f:
                    try:
                        os.unlink(f)
                    except OSError:
                        pass
                return None

            try:
                ppd = cups.PPD(f)
                return ppd
            finally:
                try:
                    os.unlink(f)
                except OSError:
                    pass
        except (RuntimeError, cups.IPPError):
            nonfatalException()
            debugprint("Driverless PPD validation failed for %s" % ppdname)
            return None
        finally:
            self.cups._end_operation()

    def _ensure_driverless_ppd_in_cache(self, ppdname, validated_ppd):
        if not (isinstance(ppdname, str) and ppdname.startswith("driverless:")
                and not ppdname.startswith("driverless-fax:")):
            return

        if not hasattr(self, 'driverless_ppds') or self.driverless_ppds is None:
            self.driverless_ppds = {}

        if ppdname in self.driverless_ppds:
            return

        target_norm = urllib.parse.unquote(ppdname).rstrip('/')
        for k in self.driverless_ppds:
            if urllib.parse.unquote(k).rstrip('/') == target_norm:
                self.driverless_ppds[ppdname] = self.driverless_ppds[k].copy()
                return

        entry = {}
        if validated_ppd is not None and hasattr(validated_ppd, 'findAttr'):
            nickname = validated_ppd.findAttr("NickName")
            manufacturer = validated_ppd.findAttr("Manufacturer")
            if nickname and nickname.value:
                mm = nickname.value
                mfg = manufacturer.value if manufacturer and manufacturer.value else ""
                if mfg and mm.lower().startswith(mfg.lower() + "(r)"):
                    mm = mfg + mm[len(mfg)+3:]
                elif mfg and mm.lower().startswith(mfg.lower() + " (r)"):
                    mm = mfg + mm[len(mfg)+4:]
                entry["ppd-make-and-model"] = mm
            if manufacturer and manufacturer.value:
                entry["ppd-make"] = manufacturer.value
        if not entry.get("ppd-make-and-model"):
            entry["ppd-make-and-model"] = ppdname
        entry.setdefault("ppd-type", "pdf")
        entry.setdefault("ppd-natural-language", "en")
        self.driverless_ppds[ppdname] = entry

    def _add_validated_driverless_ppd_to_catalog(self, ppdname):
        if not (isinstance(ppdname, str) and ppdname.startswith("driverless:") and
                not ppdname.startswith("driverless-fax:")):
            return

        if self.ppds is None or not getattr(self, 'driverless_ppds', None):
            return

        entry = self.driverless_ppds.get(ppdname)
        alt_ppdname = None
        if not entry:
            alt_ppdname = ppdname[:-1] if ppdname.endswith('/') else ppdname + '/'
            entry = self.driverless_ppds.get(alt_ppdname)

        if not entry:
            target_norm = urllib.parse.unquote(ppdname).rstrip('/')
            for k, v in self.driverless_ppds.items():
                if urllib.parse.unquote(k).rstrip('/') == target_norm:
                    entry = v
                    alt_ppdname = k
                    break

        if not entry:
            cached_name = getattr(self, '_cached_driverless_ppd_name', None)
            if cached_name and cached_name in self.driverless_ppds:
                target_norm = urllib.parse.unquote(ppdname).rstrip('/')
                cached_norm = urllib.parse.unquote(cached_name).rstrip('/')
                if cached_norm == target_norm:
                    entry = self.driverless_ppds[cached_name]
                    alt_ppdname = cached_name

        if not entry:
            return

        if hasattr(self.ppds, 'ppds'):
            if ppdname not in self.ppds.ppds or (alt_ppdname and alt_ppdname not in self.ppds.ppds):
                self.ppds.ppds[ppdname] = entry.copy()
                if alt_ppdname:
                    self.ppds.ppds[alt_ppdname] = entry.copy()
                self.ppds.makes = None
                self.ppds.lmakes = None
                self.ppds.lmodels = None
                self.ppds.ids = None
        elif isinstance(self.ppds, dict):
            self.ppds[ppdname] = entry.copy()
            if alt_ppdname:
                self.ppds[alt_ppdname] = entry.copy()

    def _remove_driverless_ppd_from_catalog(self, uri=None):
        if not uri or not self.ppds:
            return

        catalog = getattr(self.ppds, 'ppds', self.ppds)
        if not isinstance(catalog, dict):
            return

        key = uri if uri.startswith("driverless:") else "driverless:" + uri
        norm_key = urllib.parse.unquote(key).rstrip('/')

        to_remove = [k for k in list(catalog.keys())
                     if k == key or (isinstance(k, str) and urllib.parse.unquote(k).rstrip('/') == norm_key)]

        if to_remove:
            for k in to_remove:
                catalog.pop(k, None)
            if hasattr(self.ppds, 'makes'):
                self.ppds.makes = None
                self.ppds.lmakes = None
                self.ppds.lmodels = None
                self.ppds.ids = None

        if getattr(self, 'driverless_ppds', None) and isinstance(self.driverless_ppds, dict):
            dl_remove = [k for k in list(self.driverless_ppds.keys())
                         if k == key or (isinstance(k, str) and urllib.parse.unquote(k).rstrip('/') == norm_key)]
            for k in dl_remove:
                self.driverless_ppds.pop(k, None)

        if getattr(self, '_cached_driverless_ppd_name', None):
            cached_norm = urllib.parse.unquote(self._cached_driverless_ppd_name).rstrip('/')
            if self._cached_driverless_ppd_name == key or cached_norm == norm_key:
                self._cached_driverless_ppd = None
                self._cached_driverless_ppd_name = None

    def _installPrinterFromDeviceID (self, devid, page_nr, step):
        ppdname = None
        status = None
        self.id_matched_ppdnames = []

        search_uri = self.device.uri
        if getattr(self.device, '_driverless_failed', False):
            search_uri = None

        try:
            if getattr(self.device, 'driverless', False):
                ppdname = "driverless:%s" % self.device.uri
                validated_ppd = self._validateDriverlessPPD(ppdname)

                if getattr(self, 'device', None) is None or getattr(self, '_op_abandoned', False) or getattr(self, '_cancelled', False):
                    return self.INSTALL_RESULT_DONE

                if validated_ppd is None:
                    debugprint("Driverless PPD validation failed; abandoning driverless mode completely")
                    self.device.driverless = False
                    self.device._driverless_failed = True
                    self.searchedfordriverpackages = True
                    self.exactdrivermatch = False
                    self._remove_driverless_ppd_from_catalog(self.device.uri)
                    ppdname = None
                    status = None
                    self.id_matched_ppdnames = []
                else:
                    self._cached_driverless_ppd = validated_ppd
                    self._cached_driverless_ppd_name = ppdname
                    status = "exact"
                    self._ensure_driverless_ppd_in_cache(ppdname, validated_ppd)
                    self._add_validated_driverless_ppd_to_catalog(ppdname)
            elif self.dialog_mode == "download_driver":
                ppdname = "download"
                status = "generic"
            elif self.remotecupsqueue:
                # We have a remote CUPS queue, let the client queue
                # stay raw so that the driver on the server gets used
                if self.ppd is None:
                    ppdname = 'raw'
                    self.ppd = ppdname
                name = self.remotecupsqueue
                name = self.makeNameUnique (name)
                self.entNPName.set_text (name)
                status = "exact"
            elif (self.device.id or
                  (self.device.make_and_model and
                   self.device.make_and_model != "Unknown") or
                  devid):
                if self.device.id:
                    id_dict = self.device.id_dict
                elif devid:
                    id_dict = cupshelpers.parseDeviceID (devid)
                else:
                    id_dict = {}
                    (id_dict["MFG"],
                     id_dict["MDL"]) = cupshelpers.ppds.\
                         ppdMakeModelSplit (self.device.make_and_model)
                    id_dict["DES"] = ""
                    id_dict["CMD"] = []
                    devid = "MFG:%s;MDL:%s;" % (id_dict["MFG"],
                                                id_dict["MDL"])

                fit = self.ppds.\
                    getPPDNamesFromDeviceID (id_dict["MFG"],
                                             id_dict["MDL"],
                                             id_dict["DES"],
                                             id_dict["CMD"],
                                             search_uri,
                                             self.device.make_and_model)
                debugprint ("Suitable PPDs found: %s" % repr(fit))
                fit_before_override = fit.copy()
                matched_ppd = None
                if not getattr(self.device, '_driverless_failed', False):
                    cached_name = getattr(self, '_cached_driverless_ppd_name', None)
                    target_ppd = ("driverless:%s" % search_uri) if search_uri else None
                    if cached_name and target_ppd:
                        target_norm = urllib.parse.unquote(target_ppd).rstrip('/')
                        cached_norm = urllib.parse.unquote(cached_name).rstrip('/')
                        if cached_norm != target_norm:
                            cached_name = None
                    elif cached_name and not target_ppd:
                        cached_name = None

                    if cached_name:
                        self._add_validated_driverless_ppd_to_catalog(cached_name)
                    if target_ppd and target_ppd != cached_name:
                        self._add_validated_driverless_ppd_to_catalog(target_ppd)

                    catalog = getattr(self.ppds, 'ppds', self.ppds) if self.ppds is not None else {}
                    if cached_name and cached_name in catalog:
                        matched_ppd = cached_name
                    elif target_ppd and target_ppd in catalog:
                        matched_ppd = target_ppd
                    elif target_ppd:
                        alt_target = target_ppd[:-1] if target_ppd.endswith('/') else target_ppd + '/'
                        if alt_target in catalog:
                            matched_ppd = alt_target
                        else:
                            target_norm = urllib.parse.unquote(target_ppd).rstrip('/')
                            for k in catalog.keys():
                                if isinstance(k, str) and k.startswith("driverless:") and not k.startswith("driverless-fax:"):
                                    if urllib.parse.unquote(k).rstrip('/') == target_norm:
                                        matched_ppd = k
                                        break

                    if matched_ppd:
                        fit = {k: v for k, v in fit.items() if v != getattr(self.ppds, 'FIT_NONE', 'none')}
                        fit[matched_ppd] = getattr(self.ppds, 'FIT_EXACT', 'exact')

                # self.ppds is shared across printer selections and may retain
                # validated driverless PPDs from a different selected device.
                selected_driverless = (
                    "driverless:%s" % search_uri if search_uri else None)
                selected_driverless_norm = (
                    urllib.parse.unquote(selected_driverless).rstrip('/')
                    if selected_driverless else None)
                fit = {
                    name: score for name, score in fit.items()
                    if not (isinstance(name, str) and
                            name.startswith("driverless:") and
                            not name.startswith("driverless-fax:") and
                            (selected_driverless_norm is None or
                             urllib.parse.unquote(name).rstrip('/') !=
                             selected_driverless_norm))
                }

                candidate_ppds = list(fit.keys())
                if matched_ppd and matched_ppd in candidate_ppds:
                    candidate_ppds.remove(matched_ppd)
                    candidate_ppds.insert(0, matched_ppd)

                ppdnamelist = self.ppds.\
                    orderPPDNamesByPreference (candidate_ppds,
                                               self.installed_driver_files,
                                               devid=id_dict, fit=fit)
                if matched_ppd and matched_ppd in ppdnamelist:
                    ppdnamelist.remove(matched_ppd)
                    ppdnamelist.insert(0, matched_ppd)

                catalog = getattr(self.ppds, 'ppds', self.ppds) if self.ppds is not None else {}
                cached_name = getattr(self, '_cached_driverless_ppd_name', None)

                debugprint ("PPDs in priority order: %s" % repr(ppdnamelist))
                if page_nr == self.PAGE_SELECT_INSTALL_METHOD and getattr(self.device, '_driverless_failed', False):
                    ppdnamelist = [p for p in ppdnamelist if not (isinstance(p, str) and p.startswith("driverless:"))]
                else:
                    driverless_candidate_validated = False
                    driverless_candidate_failed = False
                    while ppdnamelist and isinstance(ppdnamelist[0], str) and ppdnamelist[0].startswith("driverless:"):
                        candidate = ppdnamelist[0]
                        validated_ppd = self._validateDriverlessPPD(candidate)

                        if getattr(self, 'device', None) is None or getattr(self, '_op_abandoned', False) or getattr(self, '_cancelled', False):
                            return self.INSTALL_RESULT_DONE

                        if validated_ppd is None:
                            driverless_candidate_failed = True
                            ppdnamelist.pop(0)
                            continue
                        else:
                            self._cached_driverless_ppd = validated_ppd
                            self._cached_driverless_ppd_name = candidate
                            if page_nr != self.PAGE_SELECT_INSTALL_METHOD:
                                self.device.driverless = True
                            self.device._driverless_failed = False
                            self._ensure_driverless_ppd_in_cache(candidate, validated_ppd)
                            self._add_validated_driverless_ppd_to_catalog(candidate)
                            driverless_candidate_validated = True
                            break

                    if (driverless_candidate_failed and
                            not driverless_candidate_validated and
                            not any(isinstance(p, str) and p.startswith("driverless:")
                                    for p in ppdnamelist)):
                        self.device.driverless = False
                        self.device._driverless_failed = True
                        self.searchedfordriverpackages = True
                        self.exactdrivermatch = False
                        self._remove_driverless_ppd_from_catalog(self.device.uri)

                self.id_matched_ppdnames = ppdnamelist
                if ppdnamelist:
                    ppdname = ppdnamelist[0]
                    status = fit[ppdname]
                else:
                    ppdname = None
                    status = None
            elif (self.dialog_mode in ("ppd", "duplicate") and self.orig_ppd):
                attr = self.orig_ppd.findAttr("NickName")
                if not attr:
                    attr = self.orig_ppd.findAttr("ModelName")

                if attr and attr.value:
                    value = attr.value
                    if value.endswith (" (recommended)"):
                        value = value[:-14]

                    mfgmdl = cupshelpers.ppds.ppdMakeModelSplit (value)
                    (make, model) = mfgmdl

                    # Search for ppdname with that make-and-model
                    ppds = self.ppds.getInfoFromModel (make, model)
                    for ppd, info in ppds.items ():
                        if (_singleton (info.
                                        get ("ppd-make-and-model")) ==
                            value):
                            ppdname = ppd
                            break
                if ppdname:
                    status = "exact"
                else:
                    ppdname = 'raw'
                    self.ppd = ppdname
                    status = "generic"
            elif self.dialog_mode == "ppd":
                # Special CUPS names for a raw queue.
                ppdname = 'raw'
                self.ppd = ppdname
                status = "exact"
            else:
                (status, ppdname) = self.ppds.\
                    getPPDNameFromDeviceID ("Generic",
                                            "Printer",
                                            "Generic Printer",
                                            [],
                                            search_uri)
                status = "generic"
        except:
            nonfatalException ()

        if getattr(self.device, '_driverless_failed', False):
            # Broken driverless PPD: do not automatically select any fallback PPD
            # that might hijack the driver-selection UI.
            ppdname = None
            status = None
            self.id_matched_ppdnames = []
            self.searchedfordriverpackages = True

        if (not self.remotecupsqueue or self.dialog_mode == "ppd"):
            return self._installPrinterOrSearchForDriver (devid, ppdname, status, page_nr, step)

        # No operations are pending if reached.
        return self.INSTALL_RESULT_DONE

    def _installPrinterOrSearchForDriver (self, devid, ppdname, status, page_nr, step):
        try:
            if getattr(self.device, 'driverless', False) and (not self.ppds or ppdname not in getattr(self.ppds, 'ppds', {})):
                self.auto_make = "Generic"
                self.auto_model = "Driverless IPP"
                self.auto_driver = ppdname
            elif ppdname is not None and ppdname != "download" and status not in ("none", getattr(self.ppds, 'FIT_NONE', 'none')):
                self.auto_driver = ppdname
                try:
                    ppddict = self.ppds.getInfoFromPPDName (ppdname)
                    make_model = _singleton (ppddict['ppd-make-and-model'])
                    (make, model) = \
                        cupshelpers.ppds.ppdMakeModelSplit (make_model)
                    self.auto_make = make
                    self.auto_model = model
                    self.fillDriverList(make, model)
                except:
                    nonfatalException ()
            if ((status == "exact" or status == "exact-cmd") and \
                getattr(self.device, 'driverless', False) and \
                self.dialog_mode != "ppd" and \
                page_nr != self.PAGE_SELECT_INSTALL_METHOD):
                self.exactdrivermatch = True
                if step == 0:
                    page_nr = self.PAGE_INSTALLABLE_OPTIONS;
            else:
                self.exactdrivermatch = False
                if (self.dialog_mode != "ppd" and
                    self.searchedfordriverpackages == False and
                    page_nr != self.PAGE_SELECT_INSTALL_METHOD and
                    status not in ("exact", "exact-cmd") and
                    not getattr(self.device, '_driverless_failed', False) and
                    devid and len(devid) > 0 and
                    not (devid.find("MFG:generic;") >= 0 or
                         devid.find("MFG:Generic;") >= 0 or
                         devid.find("MFG:unknown") >= 0 or
                         devid.find("MFG:Unknown") >= 0 or
                         devid.find("MDL:unknown") >= 0 or
                         devid.find("MDL:Unknown") >= 0 or
                         devid.find("MFG:;") >= 0 or
                         devid.find("MDL:;") >= 0)):
                    # Query driver packages and PPD files on
                    # OpenPrinting
                    debugprint ("nextNPTab: No exact driver match, querying OpenPrinting")
                    debugprint ('nextNPTab: Searching for "%s"' % devid)
                    self.searchedfordriverpackages = True

                    self.opreq = OpenPrintingRequest ()
                    self._show_searching_spinner(_("Searching for drivers"))

                    self.opreq_handlers = []
                    self.opreq_handlers.append (
                        self.opreq.connect (
                            'finished',
                            self.opreq_id_search_done))
                    self.opreq_handlers.append (
                        self.opreq.connect (
                            'error',
                            self.opreq_id_search_error))
                    self.opreq_user_search = False
                    self.opreq.searchPrinters (devid)

                    # Searching for drivers in OpenPrinting takes times, so
                    # let the caller know that it can't continue for now.
                    return self.INSTALL_RESULT_OPS_PENDING
        except:
            nonfatalException ()

        if not getattr(self, 'auto_make', None):
            make = ""
            model = ""
            if self.device and self.device.id_dict and self.device.id_dict.get("MFG"):
                make = self.device.id_dict["MFG"] or ""
                model = self.device.id_dict.get("MDL") or ""
            elif devid:
                try:
                    id_dict = self.device.id_dict if self.device and self.device.id else cupshelpers.parseDeviceID(devid)
                    if id_dict.get("MFG"):
                        make = id_dict["MFG"] or ""
                        model = id_dict.get("MDL") or ""
                except:
                    pass
            if not make and getattr(self.device, 'make_and_model', None):
                (m, mdl) = cupshelpers.ppds.ppdMakeModelSplit(self.device.make_and_model)
                make = m or ""
                if not model:
                    model = mdl or ""

            self.auto_make = make
            self.auto_model = model

        if self.ppds is not None:
            if (self.dialog_mode == "ppd" or
                    (self.dialog_mode != "download_driver" and
                     not self.remotecupsqueue and page_nr != self.PAGE_DOWNLOAD_DRIVER)):
                self.fillMakeList()

        # No operations are pending if reached.
        return self.INSTALL_RESULT_DONE

    def opreq_id_search_done (self, opreq, printers, drivers):
        for handler in self.opreq_handlers:
            opreq.disconnect (handler)

        self.opreq_user_search = False
        self.opreq_handlers = None
        self.opreq = None
        self._hide_searching_spinner()


        # Check whether we have found something
        if len (printers) < 1:
            # No.
            ready (self.NewPrinterWindow)

            self.founddownloadabledrivers = False
            if self.dialog_mode == "download_driver":
                self.on_NPCancel(None)
            else:
                self.nextNPTab ()
        else:
            self.downloadable_printers = printers
            self.downloadable_drivers = drivers
            self.founddownloadabledrivers = True

            try:
                self.NewPrinterWindow.show()
                self.setNPButtons()

                if not self.fillDownloadableDrivers():
                    ready(self.NewPrinterWindow)
                    self.founddownloadabledrivers = False
                    if self.dialog_mode == "download_driver":
                        self.on_NPCancel(None)
                    else:
                        self.nextNPTab()
                else:
                    if self.dialog_mode == "download_driver":
                        self.nextNPTab(step=0)
                    else:
                        self.nextNPTab()
            except:
                nonfatalException ()
                self.nextNPTab ()


    def opreq_id_search_error (self, opreq, status, err):
        debugprint ("OpenPrinting request failed (%d): %s" % (status,
                                                              repr (err)))
        self.opreq_id_search_done (opreq, list(), dict())


    def _installSelectedDriverFromOpenPrinting(self):
        # Install package of the driver found on OpenPrinting
        treeview = self.tvNPDownloadableDrivers
        model, iter = treeview.get_selection ().get_selected ()
        driver = None
        if iter is not None:
            driver = model.get_value (iter, 1)
        if (driver is None or driver == 0 or 'packages' not in driver):
            return

        # Find the package name, repository, and fingerprint
        # and install the package
        if not self.installdriverpackage (driver) or \
                len(self.installed_driver_files) <= 0:
            return

        # We actually installed a package, delete the
        # PPD list to get it regenerated
        self.ppds = None
        if self.dialog_mode != "download_driver":
            if (not self.device.id and
                (not self.device.make_and_model or
                 self.device.make_and_model ==
                 "Unknown") and
                self.downloadable_driver_for_printer):
                self.device.make_and_model = \
                    self.downloadable_driver_for_printer

    def setNPButtons(self):
        nr = self.ntbkNewPrinter.get_current_page()

        if self.dialog_mode == "device":
            self.btnNPBack.hide()
            self.btnNPForward.hide()
            self.btnNPApply.show()
            try:
                uri = self.getDeviceURI ()
                valid = validDeviceURI (uri)
            except AttributeError:
                # No device selected yet.
                valid = False
            self.btnNPApply.set_sensitive (valid)
            return

        if self.dialog_mode == "ppd":
            if nr == self.PAGE_APPLY:
                if not self.installable_options:
                    # There are no installable options, so this is the
                    # last page.
                    debugprint ("No installable options")
                    self.btnNPForward.hide ()
                    self.btnNPApply.show ()
                else:
                    self.btnNPForward.show ()
                    self.btnNPApply.hide ()
                return
            elif nr == self.PAGE_INSTALLABLE_OPTIONS:
                self.btnNPForward.hide()
                self.btnNPApply.show()
                return
            else:
                self.btnNPForward.show()
                self.btnNPApply.hide()
            if nr == self.PAGE_SELECT_INSTALL_METHOD:
                self.btnNPBack.hide()
                self.btnNPForward.show()
                downloadable_selected = False
                if self.rbtnNPDownloadableDriverSearch.get_active ():
                    combobox = self.cmbNPDownloadableDriverFoundPrinters
                    iter = combobox.get_active_iter ()
                    if iter and combobox.get_model ().get_value (iter, 1):
                        downloadable_selected = True

                self.btnNPForward.set_sensitive(bool(
                        (self.rbtnNPFoomatic.get_active() and
                         self.tvNPMakes.get_cursor()[0] is not None) or
                        self.filechooserPPD.get_filename() or
                        downloadable_selected))
                return
            else:
                self.btnNPBack.show()

        if self.dialog_mode == "download_driver":
            self.btnNPBack.hide()
            self.btnNPForward.hide()
            self.btnNPApply.show()

            accepted = self._is_driver_license_accepted()
            self.btnNPApply.set_sensitive(accepted)
            return

        # class/printer

        if nr == self.PAGE_SELECT_DEVICE:
            valid = False
            try:
                uri = self.getDeviceURI ()
                valid = validDeviceURI (uri)
            except AttributeError:
                # No device selected yet.
                valid = False
            except:
                nonfatalException ()
            self.btnNPForward.set_sensitive(valid)
            self.btnNPBack.hide ()
        else:
            self.btnNPBack.show()

        self.btnNPForward.show()
        self.btnNPApply.hide()

        if nr == self.PAGE_DESCRIBE_PRINTER:
            self.btnNPBack.show()
            if self.dialog_mode == "printer" or \
                    self.dialog_mode == "printer_with_uri" or \
                    (self.dialog_mode == "duplicate" and
                     getattr(self, 'duplicate_driver_selection', False)):
                self.btnNPForward.hide()
                self.btnNPApply.show()
                self.btnNPApply.set_sensitive(
                    checkNPName(self.printers, self.entNPName.get_text()))
            elif (self.dialog_mode == "duplicate" and
                  not getattr(self, 'installable_options', False)):
                self.btnNPForward.hide()
                self.btnNPApply.show()
                self.btnNPApply.set_sensitive(
                    checkNPName(self.printers, self.entNPName.get_text()))
            if self.dialog_mode == "class":
                # This is the first page for the New Class dialog, so
                # hide the Back button.
                self.btnNPBack.hide ()
            if self.dialog_mode == "printer_with_uri" and \
                    (self.remotecupsqueue or \
                         (self.exactdrivermatch and \
                              not self.installable_options)):
                self.btnNPBack.hide ()

            if hasattr(self, 'btnNPChooseDriver') and self.btnNPChooseDriver:
                self.btnNPChooseDriver.show()
        if nr == self.PAGE_SELECT_INSTALL_METHOD:
            downloadable_selected = False
            if self.rbtnNPDownloadableDriverSearch.get_active ():
                combobox = self.cmbNPDownloadableDriverFoundPrinters
                iter = combobox.get_active_iter ()
                if iter and combobox.get_model ().get_value (iter, 1):
                    downloadable_selected = True

            self.btnNPForward.set_sensitive(bool(
                self.rbtnNPFoomatic.get_active() or
                self.filechooserPPD.get_filename() or
                downloadable_selected))
            # If we have an auto-detected printer for which there was no
            # driver found, we have already the URI and so this step is
            # not needed in the wizard. This makes manufacturer?PPD selection
            # the first step
            if self.dialog_mode == "printer_with_uri":
                self.btnNPBack.hide()
        if nr == self.PAGE_CHOOSE_DRIVER_FROM_DB:
            model, iter = self.tvNPDrivers.get_selection().get_selected()
            self.btnNPForward.set_sensitive(bool(iter))
        if nr == self.PAGE_CHOOSE_CLASS_MEMBERS:
            self.btnNPForward.hide()
            self.btnNPApply.show()
            self.btnNPApply.set_sensitive(
                bool(getCurrentClassMembers(self.tvNCMembers)))
        if nr == self.PAGE_INSTALLABLE_OPTIONS:
            if self.dialog_mode == "printer_with_uri" and \
                    self.exactdrivermatch:
                self.btnNPBack.hide ()
            elif (self.dialog_mode == "duplicate" and
                not getattr(self, 'duplicate_driver_selection', False)):
                self.btnNPForward.hide ()
                self.btnNPApply.show ()
                self.btnNPApply.set_sensitive(
                    checkNPName(self.printers, self.entNPName.get_text()))
        if nr == self.PAGE_DOWNLOAD_DRIVER:
            accepted = self._is_driver_license_accepted()
            self.btnNPForward.set_sensitive(accepted)

    def _is_driver_license_accepted(self):
        current_page = self.ntbkNPDownloadableDriverProperties.get_current_page()
        if current_page == self.PAGE_SELECT_DEVICE:
            return self.rbtnNPDownloadLicenseYes.get_active ()

        treeview = self.tvNPDownloadableDrivers
        model, iter = treeview.get_selection ().get_selected ()
        if not iter:
            path, column = treeview.get_cursor()
            if path:
                iter = model.get_iter (path)
        return iter is not None

    def on_entNPName_changed(self, widget):
        # restrict
        text = widget.get_text()
        new_text = text
        new_text = new_text.replace("/", "")
        new_text = new_text.replace("#", "")
        new_text = new_text.replace(" ", "")
        if text!=new_text:
            widget.set_text(new_text)
        if self.dialog_mode == "printer":
            self.btnNPApply.set_sensitive(
                checkNPName(self.printers, new_text))
        else:
            self.btnNPForward.set_sensitive(
                checkNPName(self.printers, new_text))

    def fetchDevices(self, network=False, current_uri=None):
        debugprint ("fetchDevices")

        # Search for Bluetooth printers together with the network printers
        # as the Bluetooth search takes rather long time
        all_network_schemes = ["dnssd", "snmp", "driverless", "bjnp", "bluetooth"]
        network_schemes = ["dnssd", "snmp", "driverless", "bjnp", "bluetooth"]
        error_handler = self.error_getting_devices
        if network == False:
            reply_handler = (lambda x, y:
                                 self.local_devices_reply (x, y,
                                                           current_uri))
            cupshelpers.getDevices (self.fetchDevices_conn,
                                    exclude_schemes=all_network_schemes,
                                    reply_handler=reply_handler,
                                    error_handler=error_handler)
        else:
            reply_handler = (lambda x, y:
                                 self.network_devices_reply (x, y,
                                                             current_uri))
            cupshelpers.getDevices (self.fetchDevices_conn,
                                    include_schemes=network_schemes,
                                    reply_handler=reply_handler,
                                    error_handler=error_handler)

    def error_getting_devices (self, conn, exc):
        # Just ignore the error.
        debugprint ("Error fetching devices: %s" % repr (exc))
        self.fetchDevices_conn._end_operation ()
        self.fetchDevices_conn.destroy ()
        self.fetchDevices_conn = None
        # Display any devices buffered before the error, then clear.
        if self._pending_devices is not None:
            pending = self._pending_devices
            self._pending_devices = None
            self.add_devices (pending, None, no_more=True)
        else:
            self._hide_searching_spinner ()

    def local_devices_reply (self, conn, result, current_uri):
        # Buffer local devices rather than displaying them immediately.
        # This prevents the UI from flickering when a legacy USB device
        # is briefly shown and then later suppressed/replaced by its
        # IPP-over-USB counterpart discovered during the network/DNS-SD phase.
        self._pending_devices = result.copy()

        self.check_firewall_before_network_discovery (current_uri)

    def network_devices_reply (self, conn, result, current_uri):
        self.fetchDevices_conn._end_operation ()
        self.fetchDevices_conn.destroy ()
        self.fetchDevices_conn = None

        # Separate devices that need DNS-SD resolution.
        need_resolving = {}
        for uri, device in result.items ():
            if dnssdresolve.needs_service_resolution (uri):
                need_resolving[uri] = device

        for uri in need_resolving.keys ():
            del result[uri]

        # Merge non-DNS-SD network devices into the pending buffer.
        if self._pending_devices is None:
            self._pending_devices = result.copy()
        else:
            self._pending_devices.update (result)

        if len (need_resolving) > 0:
            # DNS-SD resolution required — keep buffering.
            resolver = dnssdresolve.DNSSDHostNamesResolver (need_resolving)
            resolver.resolve (reply_handler=lambda devices:
                                  self.dnssd_resolve_reply (current_uri,
                                                            devices))
        else:
            # No DNS-SD resolution needed — display the final device list.
            pending = self._pending_devices
            self._pending_devices = None
            self.add_devices (pending, current_uri, no_more=True)

        self.check_firewall ()

    def dnssd_resolve_reply (self, current_uri, devices):
        # Merge resolved DNS-SD devices into the pending buffer and
        # display the complete device list exactly once.
        if self._pending_devices is None:
            self._pending_devices = {}
        self._pending_devices.update (devices)

        pending = self._pending_devices
        self._pending_devices = None
        self.add_devices (pending, current_uri, no_more=True)

        self.check_firewall ()

    def get_hpfax_device_id(self, faxuri):
        new_environ = os.environ.copy()
        new_environ['LC_ALL'] = "C"
        new_environ['DISPLAY'] = ""
        args = ["hp-info", "-x", "-i", "-d" + faxuri]
        debugprint (faxuri + ": " + repr(args))
        try:
            p = subprocess.Popen (args, env=new_environ, close_fds=True,
                                  stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE)
            (stdout, stderr) = p.communicate ()
        except:
            # Problem executing command.
            return None

        faxtype = -1
        for line in stdout.decode ().split ("\n"):
            if line.find ("fax-type") == -1:
                continue
            res = re.search (r"(\d+)", line)
            if res:
                resg = res.groups()
                try:
                    faxtype = int(resg[0])
                except:
                    faxtype = -1
            if faxtype >= 0:
                break
        if faxtype <= 0:
            return None
        elif faxtype == 4:
            return 'MFG:HP;MDL:Fax 2;DES:HP Fax 2;'
        else:
            return 'MFG:HP;MDL:Fax;DES:HP Fax;'

    def get_hplip_scan_type_for_uri(self, uri):
        args = ["hp-query", "-k", "scan-type", "-d", uri]
        debugprint (uri + ": " + repr(args))
        try:
            p = subprocess.Popen (args, close_fds=True,
                                  stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE)
            (stdout, stderr) = p.communicate ()
            if p.returncode != 0:
                return None
        except:
            # Problem executing command.
            return None

        scan_type = stdout.decode ().strip ()
        fields = scan_type.split ("=", 1)
        if len (fields) < 2:
            return None

        value = fields[1]
        if value == '0':
            return None

        return value

    def get_hplip_uri_for_network_printer(self, host, mode):
        if mode == "print": mod = "-c"
        elif mode == "fax": mod = "-f"
        else: mod = "-c"
        args = ["hp-makeuri", mod, host]
        debugprint (host + ": " + repr(args))
        uri = None
        try:
            p = subprocess.Popen (args, close_fds=True,
                                  stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE)
            (stdout, stderr) = p.communicate ()
            if p.returncode != 0:
                return None
        except:
            # Problem executing command.
            return None

        uri = stdout.decode ().strip ()
        return uri

    def getNetworkPrinterMakeModel(self, host=None, device=None):
        """
        Try to determine the make and model for the currently selected
        network printer, and store this in the data structure for the
        printer.
        Returns (hostname or None, uri or None).
        """
        uri = None
        if device is None:
            device = self.device
        # Determine host name/IP
        if host is None:
            s = device.uri.find ("://")
            if s != -1:
                s += 3
                e = device.uri[s:].find (":")
                if e == -1: e = device.uri[s:].find ("/")
                if e == -1: e = device.uri[s:].find ("?")
                if e == -1: e = len (device.uri)
                host = device.uri[s:s+e]
        # Try to get make and model via SNMP
        if host:
            args = ["/usr/lib/cups/backend/snmp", host]
            debugprint (host + ": " + repr(args))
            stdout = None
            try:
                p = subprocess.Popen (args, close_fds=True,
                                      stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE)
                (stdout, stderr) = p.communicate ()
                if p.returncode != 0:
                    stdout = None
            except:
                # Problem executing command.
                pass

            if stdout is not None:
                try:
                    line = stdout.decode ('utf-8').strip ()
                except UnicodeDecodeError:
                    # Work-around snmp backend output encoded as iso-8859-1 (despire RFC 2571).
                    # If it's neither iso-8859-1, make a best guess by ignoring problematic bytes.
                    line = stdout.decode (encoding='iso-8859-1', errors='ignore').strip ()
                words = probe_printer.wordsep (line)
                n = len (words)
                if n < 4:
                    words.extend (['','','',''])
                    words = words[:4]
                    n = 4
                elif n > 6:
                    words = words[:6]
                    n = 6

                if n == 6:
                    (device_class, uri, make_and_model,
                     info, device_id, device_location) = words
                elif n == 5:
                    (device_class, uri, make_and_model,
                     info, device_id) = words
                elif n == 4:
                    (device_class, uri, make_and_model, info) = words

                if n == 4:
                    # No Device ID given so we'll have to make one
                    # up.
                    debugprint ("No Device ID from snmp backend")
                    (mk, md) = cupshelpers.ppds.\
                        ppdMakeModelSplit (make_and_model)
                    device.id = "MFG:%s;MDL:%s;DES:%s %s;" % (mk, md,
                                                              mk, md)
                else:
                    debugprint ("Got Device ID: %s" % device_id)
                    device.id = device_id

                device.id_dict = cupshelpers.parseDeviceID (device.id)
                device.make_and_model = make_and_model
                device.info = info
                if n == 6:
                    device.location = device_location

        return (host, uri)

    def fillDeviceTab(self, current_uri=None):
        self.device_selected = -1
        model = Gtk.TreeStore (str,                   # device-info
                               GObject.TYPE_PYOBJECT, # PhysicalDevice obj
                               bool)                  # Separator?
        other = cupshelpers.Device('', **{'device-info' :_("Enter URI")})
        physother = PhysicalDevice (other)
        self.devices = [physother]
        uri_iter = model.append (None, row=[physother.get_info (),
                                            physother, False])

        # Network Printer (DNS-SD)
        dnssd_iter = model.append (None, row=[_("Network Printer (DNS-SD)"),
                                               None,
                                               False])
        model.append(dnssd_iter, row=[_("Searching..."), None, False])

        # Network Printer (Legacy)
        legacy_iter = model.append (None, row=[_("Network Printer (Legacy)"),
                                                None,
                                                False])
        model.append(legacy_iter, row=[_("Searching..."), None, False])

        # Find Network Printer (separate top-level entry)
        find_nw_dict = { 'device-class': 'network',
                         'device-info': _("Find Network Printer") }
        find_nw = cupshelpers.Device ('network', **find_nw_dict)
        find_nw_iter = model.append (None, row=[find_nw_dict['device-info'],
                                                  PhysicalDevice (find_nw), False])

        # Windows Printer via SAMBA (separate top-level entry)
        smbdev_dict = { 'device-class': 'network',
                        'device-info': _("Windows Printer via SAMBA") }
        smbdev = cupshelpers.Device ('smb', **smbdev_dict)
        find_smb_iter = model.append (None, row=[smbdev_dict['device-info'],
                                                   PhysicalDevice (smbdev), False])

        self.devices_uri_iter = uri_iter
        self.devices_dnssd_iter = dnssd_iter
        self.devices_legacy_iter = legacy_iter
        self.devices_find_nw_iter = find_nw_iter
        self.devices_network_fetched = False
        self._pending_devices = None
        self._pending_network_discovery = None
        self._deferred_network_discovery = None
        self.tvNPDevices.set_model (model)
        self.entNPTDevice.set_text ('')
        self.expNPDeviceURIs.hide ()
        column = self.tvNPDevices.get_column (0)
        self.tvNPDevices.set_cursor (Gtk.TreePath(), column, False)

        self.current_uri = current_uri
        self.firewall = None
        debugprint ("Fetching devices")
        self.start_fetching_devices ()

    def check_firewall_before_network_discovery (self, current_uri):
        host = getattr (self, '_host', '') or ''
        if (getattr (self, 'firewall', None) is not None or
            not (host == 'localhost' or host.startswith ('/')) or
            getattr (self, '_blocking_operation_in_flight', False) or
            getattr (self, '_cancelled', False)):
            self.fetchDevices (network=True, current_uri=current_uri)
            return

        pending = (self.fetchDevices_conn, current_uri)
        self._pending_network_discovery = pending
        firewall = None
        delivered = False

        def first_delivery ():
            nonlocal delivered
            if delivered:
                return False
            delivered = True
            return (getattr (self, 'firewall', None) is firewall and
                    getattr (self, '_pending_network_discovery', None) is pending)

        def reply (data):
            if first_delivery ():
                self.on_firewall_read (data, pending)

        def error (exc):
            if first_delivery ():
                debugprint ("Error reading firewall: %r" % exc)
                self.firewall = None
                self._finish_pending_network_discovery ()

        try:
            firewall = self.firewall = self._get_firewall ()
            firewall.read (reply_handler=reply, error_handler=error)
        except Exception as exc:
            error (exc)

    def _firewall_reply_is_stale (self):
        notebook = getattr (self, 'ntbkNewPrinter', None)
        return (getattr (self, '_blocking_operation_in_flight', False) or
                getattr (self, '_cancelled', False) or
                (notebook is not None and
                 notebook.get_current_page () != self.PAGE_SELECT_DEVICE))

    def _finish_pending_network_discovery (self):
        pending = getattr (self, '_pending_network_discovery', None)
        if pending is None:
            return

        self._pending_network_discovery = None
        conn, current_uri = pending
        if self.fetchDevices_conn is not conn:
            # Cancellation or device selection already destroyed this connection.
            return
        if self._firewall_reply_is_stale ():
            self.firewall = None
            if (getattr (self, '_blocking_operation_in_flight', False) and
                self._can_resume_network_discovery (conn)):
                self._deferred_network_discovery = pending
                return
            self._drop_network_discovery (conn)
            return

        # The local fetch already started the spinner and the CUPS operation.
        # Reuse that connection until the network reply or error closes it.
        try:
            self.fetchDevices (network=True, current_uri=current_uri)
        except Exception as exc:
            self.error_getting_devices (conn, exc)

    def _can_resume_network_discovery (self, conn):
        notebook = getattr (self, 'ntbkNewPrinter', None)
        return (self.fetchDevices_conn is conn and
                not getattr (self, '_cancelled', False) and
                notebook is not None and
                notebook.get_current_page () == self.PAGE_SELECT_DEVICE)

    def _drop_network_discovery (self, conn):
        active_conn = self.fetchDevices_conn
        if active_conn is not None and active_conn is not conn:
            return
        self._pending_devices = None
        if active_conn is conn:
            conn._end_operation ()
            conn.destroy ()
            self.fetchDevices_conn = None
        self._hide_searching_spinner ()

    def _resume_deferred_network_discovery (self):
        deferred = getattr (self, '_deferred_network_discovery', None)
        if deferred is None:
            return

        self._deferred_network_discovery = None
        conn, current_uri = deferred
        if self._can_resume_network_discovery (conn):
            self._show_searching_spinner (_("Searching for printers"))
            self.check_firewall_before_network_discovery (current_uri)
        else:
            self._drop_network_discovery (conn)

    def on_firewall_read (self, data, pending=None):
        # A delayed reply must not interrupt blocking work or prompt a user
        # who has left device selection. Clearing the firewall permits a retry.
        if self._firewall_reply_is_stale ():
            self.firewall = None
            if pending is not None:
                self._finish_pending_network_discovery ()
            return
        f = getattr (self, 'firewall', None)
        try:
            if f.check_mdns_allowed ():
                debugprint("Firewall all OK, no changes needed")
                if pending is not None:
                    self._finish_pending_network_discovery ()
                return

            secondary_text = TEXT_adjust_firewall + "\n\n"
            secondary_text += ("- " +
                               _("Allow all incoming mDNS traffic") + "\n")
            f.add_service (firewallsettings.MDNS_SERVICE)

            debugprint ("Asking for permission to adjust firewall:\n%s" %
                        secondary_text)
            dialog = Gtk.MessageDialog (parent=self.NewPrinterWindow,
                                        modal=True, destroy_with_parent=True,
                                        message_type=Gtk.MessageType.QUESTION,
                                        buttons=Gtk.ButtonsType.NONE,
                                        text= _("Adjust Firewall"))
            dialog.format_secondary_markup (secondary_text)
            dialog.add_buttons (_("Do It Later"), Gtk.ResponseType.NO,
                                _("Adjust Firewall"), Gtk.ResponseType.YES)
            dialog.firewall = f
            dialog.network_discovery = pending
            dialog.connect ('response', self.adjust_firewall_response)
            dialog.show ()
        except (dbus.DBusException, Exception):
            nonfatalException ()
            if (pending is not None and
                getattr (self, '_pending_network_discovery', None) is pending):
                self.firewall = None
                self._finish_pending_network_discovery ()


    def adjust_firewall_response (self, dialog, response):
        firewall = getattr (dialog, 'firewall', None)
        pending = getattr (dialog, 'network_discovery', None)
        dialog.destroy ()
        if response == Gtk.ResponseType.YES:
            try:
                if firewall is None:
                    firewall = getattr (self, 'firewall', None)
                firewall.write ()
            except Exception:
                nonfatalException ()

        if pending is not None:
            if getattr (self, '_pending_network_discovery', None) is pending:
                self._finish_pending_network_discovery ()
            return

        if firewall is not getattr (self, 'firewall', None):
            return

        # Defense in depth: a dialog shown before a blocking operation
        # started must not refresh devices mid-operation if it is answered
        # while one is in flight (normally unreachable, as the dialog is
        # modal over the wizard, but the nested MainLoop can deliver the
        # response late). The firewall write above is still honoured; only
        # the device refresh is skipped, and clearing self.firewall lets
        # check_firewall() re-run the read later.
        if (getattr (self, '_blocking_operation_in_flight', False) or
            getattr (self, '_cancelled', False)):
            self.firewall = None
            return

        debugprint ("Fetching network devices after firewall dialog response")
        self._show_searching_spinner (_("Searching for printers"))
        self.fetchDevices_conn = asyncconn.Connection ()
        self.fetchDevices_conn._begin_operation (_("fetching device list"))
        self.fetchDevices (network=True)

    def start_fetching_devices (self):
        self._show_searching_spinner (_("Searching for printers"))

        self.fetchDevices_conn = asyncconn.Connection ()
        self.fetchDevices_conn._begin_operation (_("fetching device list"))
        self.fetchDevices (network=False, current_uri=self.current_uri)
        del self.current_uri

    def _show_searching_spinner (self, text=""):
        page_nr = self.ntbkNewPrinter.get_current_page() if hasattr(self, 'ntbkNewPrinter') else -1
        if page_nr == self.PAGE_SELECT_DEVICE and getattr(self, '_searching_stack', None) is not None:
            if text:
                self._searching_label.set_markup("<b>%s</b>" % text)
                self._searching_label.show()
            else:
                self._searching_label.hide()
            self._searching_spinner.start ()
            self._searching_stack.set_visible_child_name("spinner")
        elif getattr(self, '_overlay_vbox', None) is not None:
            if getattr(self, '_driver_ppd_loading', False):
                return
            if (getattr(self, '_driver_selection_stack', None) is not None and
                    self._driver_selection_stack.get_visible_child_name() == "loading"):
                return
            if text:
                self._overlay_label.set_markup("<b>%s</b>" % text)
                self._overlay_label.show()
            else:
                self._overlay_label.hide()
            self._overlay_spinner.show ()
            self._overlay_spinner.start ()
            self._overlay_vbox.show ()

    def _hide_searching_spinner (self):
        if getattr(self, '_searching_stack', None) is not None:
            self._searching_spinner.stop ()
            self._searching_stack.set_visible_child_name("notebook")
        if getattr(self, '_overlay_vbox', None) is not None:
            self._overlay_spinner.stop ()
            self._overlay_vbox.hide ()

    def _show_legacy_usb_warning(self):
        """
        Show a warning dialog when the user selects legacy USB while IPP-over-USB is available.
        Returns True if user confirms (continues with USB), False if user cancels (stays with IPP-over-USB).
        """
        dialog = Gtk.MessageDialog(
            parent=self.NewPrinterWindow,
            modal=True,
            destroy_with_parent=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.NONE,
            text=_("Legacy USB connection is not recommended"))
        dialog.format_secondary_text(_(
            "Using a legacy USB connection will disable driverless\n"
            "printing and scanning for this printer.\n\n"
            "You may need to install proprietary printer and scanner\n"
            "drivers.\n\n"
            "Cancel to keep the recommended IPP-over-USB connection.\n\n"
            "Do you want to switch to the legacy USB connection?"))
        dialog.add_buttons(
            _("Use LegacyUSB"), Gtk.ResponseType.YES,
            _("Cancel"), Gtk.ResponseType.NO)
        dialog.set_default_response(Gtk.ResponseType.NO)

        response = dialog.run()
        dialog.destroy()

        return response == Gtk.ResponseType.YES

    def _apply_ipp_usb_configuration(self):
        device = getattr(self, 'device', None)
        if not device:
            return

        is_ipp = dnssdresolve.is_ipp_over_usb_device(device)
        is_usb = (getattr(device, 'type', '') == 'usb' or getattr(device, 'uri', '').startswith('usb:')) and not is_ipp
        if not (is_ipp or is_usb):
            return

        phys_dev = getattr(self, 'physicaldevice', None)
        has_both = getattr(self, '_physicaldevice_has_both_connections', False)
        if not has_both and phys_dev:
            devs = phys_dev.get_devices()
            has_both = (any(dnssdresolve.is_ipp_over_usb_device(d) for d in devs) and
                        any((getattr(d, 'type', '') == 'usb' or getattr(d, 'uri', '').startswith('usb:'))
                            and not dnssdresolve.is_ipp_over_usb_device(d) for d in devs))

        if is_usb and not has_both:
            return

        usb_uri = getattr(device, 'uri', None) if is_usb else None
        if not usb_uri and phys_dev:
            for d in phys_dev.get_devices():
                if (getattr(d, 'type', '') == 'usb' or getattr(d, 'uri', '').startswith('usb:')) and not dnssdresolve.is_ipp_over_usb_device(d):
                    usb_uri = getattr(d, 'uri', None)
                    break

        sn = getattr(phys_dev, 'sn', None) or dnssdresolve._device_serial(device) or None
        try:
            ippusb.set_device_disabled(device_uri=usb_uri, disabled=is_usb, sn=sn)
        except Exception as e:
            debugprint(f"ipp-usb: failed to apply configuration: {e}")

    def _enable_and_resolve_disabled_ipp_usb_device(self):
        device = getattr(self, 'device', None)
        if not device or getattr(device, '_disabled_ipp_usb', None) is not True:
            return device

        self._set_wizard_busy(True, spinner_text=_("Enabling IPP over USB..."))
        try:
            usb_dev = getattr(device, '_legacy_usb_device', None)
            usb_uri = getattr(usb_dev, 'uri', None) if usb_dev else None
            phys_dev = getattr(self, 'physicaldevice', None)
            sn = (getattr(phys_dev, 'sn', None) or
                  dnssdresolve._device_serial(device) or
                  (dnssdresolve._device_serial(usb_dev) if usb_dev else None))

            ippusb.set_device_disabled(device_uri=usb_uri, disabled=False, sn=sn)

            timeout = 8.0
            poll_start = time.time()
            real_dev = None

            while time.time() - poll_start < timeout:
                while Gtk.events_pending():
                    Gtk.main_iteration_do(False)

                try:
                    devs = cupshelpers.getDevices(self.cups)
                    for u, d in devs.items():
                        unquoted = urllib.parse.unquote(u)
                        if u.startswith(("ipp:", "ipps:")) and "(USB)" in unquoted:
                            real_dev = d
                            break
                        if dnssdresolve.is_ipp_over_usb_device(d):
                            real_dev = d
                            break
                        if sn and dnssdresolve._device_serial(d) == sn and u.startswith(("ipp:", "ipps:")):
                            real_dev = d
                            break
                except Exception as e:
                    debugprint(f"ipp-usb: error polling CUPS: {e}")

                if real_dev is not None:
                    break
                time.sleep(0.3)

            if real_dev is None:
                debugprint("ipp-usb: re-enabled device did not appear in CUPS")
                return None

            if dnssdresolve.needs_service_resolution(real_dev.uri):
                resolved = []
                resolver = dnssdresolve.DNSSDHostNamesResolver({real_dev.uri: real_dev})
                resolver.resolve(reply_handler=lambda r: resolved.append(r))
                res_start = time.time()
                while time.time() - res_start < 4.0 and not resolved:
                    while Gtk.events_pending():
                        Gtk.main_iteration_do(False)
                    time.sleep(0.05)

            real_dev.menuentry = _("IPP over USB")
            real_dev.is_ipp_over_usb = True
            if not getattr(real_dev, 'id', None) and getattr(usb_dev, 'id', None):
                real_dev.id = usb_dev.id
            if getattr(real_dev, 'id_dict', None) and sn and not real_dev.id_dict.get('SN'):
                real_dev.id_dict['SN'] = sn

            self.device = real_dev
            if phys_dev:
                if hasattr(phys_dev, 'devices') and phys_dev.devices:
                    for idx, d in enumerate(phys_dev.devices):
                        if getattr(d, '_disabled_ipp_usb', None) is True:
                            phys_dev.devices[idx] = real_dev
                            break
                    else:
                        try:
                            phys_dev.add_device(real_dev)
                        except Exception:
                            pass

            if hasattr(self, 'tvNPDeviceURIs') and self.tvNPDeviceURIs:
                model = self.tvNPDeviceURIs.get_model()
                if model:
                    model_iter = model.get_iter_first()
                    while model_iter:
                        dev = model.get_value(model_iter, 1)
                        if getattr(dev, '_disabled_ipp_usb', None) is True:
                            model.set_value(model_iter, 1, real_dev)
                            break
                        model_iter = model.iter_next(model_iter)

            return real_dev
        finally:
            self._set_wizard_busy(False)

    def _set_wizard_busy (self, busy, spinner_text="", cancelable=True):
        if busy:
            try:
                if hasattr(self, '_overlay') and self._overlay is not None:
                    if getattr(self, '_overlay_blocker', None) is None:
                        self._overlay_blocker = Gtk.EventBox()
                        self._overlay_blocker.set_visible_window(False)
                        self._overlay_blocker.set_above_child(True)
                    if self._overlay_blocker.get_parent() is None:
                        self._overlay.add_overlay(self._overlay_blocker)
                        self._overlay_blocker.show()

                if hasattr(self, 'btnNPForward'):
                    self.btnNPForward.set_sensitive(False)
                if hasattr(self, 'btnNPApply'):
                    self.btnNPApply.set_sensitive(False)
                if hasattr(self, 'btnNPCancel'):
                    self.btnNPCancel.set_sensitive(bool(cancelable))
                if hasattr(self, 'btnNPBack'):
                    self.btnNPBack.set_sensitive(True)
            except (AttributeError, RuntimeError):
                pass

            try:
                self._show_searching_spinner(spinner_text)
            except (AttributeError, RuntimeError):
                pass
        else:
            try:
                self._hide_searching_spinner()
                if (getattr(self, '_overlay', None) is not None and
                        getattr(self, '_overlay_blocker', None) is not None and
                        self._overlay_blocker.get_parent() is self._overlay):
                    self._overlay.remove(self._overlay_blocker)
                if hasattr(self, 'btnNPCancel'):
                    self.btnNPCancel.set_sensitive(True)
                if hasattr(self, 'setNPButtons'):
                    self.setNPButtons()
            except (AttributeError, RuntimeError):
                pass

    def _run_blocking (self, op, *args, spinner_text="", cancelable=None, **kwargs):
        """Run a blocking operation on the worker thread while pumping the GTK loop.
        Keeps caller syntax/semantics synchronous, prevents UI re-entrancy except
        Back (and Cancel if cancelable), and displays the spinner immediately."""
        if cancelable is None:
            cancelable = (op == getattr(getattr(self, 'cups', None), 'getServerPPD', None) or
                          getattr(op, '__name__', '') == 'getServerPPD')
        stack = getattr(self, '_blocking_busy_stack', [])
        self._blocking_busy_stack = stack
        stack.append((spinner_text, cancelable))
        self._blocking_operation_depth = len(stack)
        self._blocking_operation_in_flight = True
        try:
            self._set_wizard_busy(True, spinner_text, cancelable=cancelable)
            if isinstance(getattr(self, 'cups', None), authconn.Connection):
                wrapper = self.cups.run_on_worker(op)
                try:
                    return wrapper(*args, _timeout=float('inf'), **kwargs)
                except TypeError as e:
                    if '_timeout' in str(e):
                        return wrapper(*args, **kwargs)
                    raise
            else:
                return op(*args, **kwargs)
        finally:
            if stack:
                stack.pop()
            self._blocking_operation_depth = len(stack)
            if self._blocking_operation_depth == 0:
                self._blocking_operation_in_flight = False
                self._set_wizard_busy(False)
                if getattr(self, 'cups', None) is not None and not getattr(self, '_cancelled', False):
                    try:
                        self.cups._cancel = False
                    except AttributeError:
                        pass
                self._resume_deferred_network_discovery ()
            else:
                outer_spinner_text, outer_cancelable = stack[-1]
                self._set_wizard_busy(True, outer_spinner_text, cancelable=outer_cancelable)

    def add_devices (self, devices, current_uri, no_more=False):
        if no_more:
            self._hide_searching_spinner ()

        current_from_batch = False
        if current_uri:
            if current_uri in devices:
                current = devices.pop(current_uri)
                current_from_batch = True
            elif current_uri.replace (":9100", "") in devices:
                current_uri = current_uri.replace (":9100", "")
                current = devices.pop(current_uri)
                current_from_batch = True
            elif no_more:
                current = cupshelpers.Device (current_uri)
                current.info = "Current device"
            else:
                current_uri = None

        devices = list(devices.values())
        if current_from_batch and current_uri and \
           not any (device.uri == current_uri for device in devices):
            current_uri = None
            current = None

        # Filter out already configured printers
        devices = _filter_configured_devices(devices, getattr(self, 'printers', None))

        # Mark duplicate URIs for deletion
        for i in range (len (devices) - 1):
            for j in range (i + 1, len (devices)):
                device1 = devices[i]
                device2 = devices[j]
                if device1.uri == "delete" or device2.uri == "delete":
                    continue
                if _normalize_uri(device1.uri) == _normalize_uri(device2.uri):
                    # Keep the one with the longer (better) device ID
                    if (not device1.id):
                        device1.uri = "delete"
                    elif (not device2.id):
                        device2.uri = "delete"
                    elif (len (device1.id) < len (device2.id)):
                        device1.uri = "delete"
                    else:
                        device2.uri = "delete"
        devices = [x for x in devices if x.uri not in ("hp", "hpfax",
                                                       "hal", "beh", "smb",
                                                       "scsi", "http", "bjnp",
                                                       "delete")]

        # Filter out bare CUPS backend entries (no host/netloc = not a real printer URI)
        devices = [x for x in devices if _has_netloc(x.uri)]
        newdevices = []
        for device in devices:
            debugprint("Adding device with URI %s" % device.uri)
            if (hasattr (device, 'address')):
                debugprint("   Device address %s" % device.address)
            if (hasattr (device, 'hostname')):
                debugprint("   Device host name %s" % device.hostname)
            physicaldevice = PhysicalDevice (device)
            debugprint ("   Created physical device %s" % repr(physicaldevice))
            try:
                i = self.devices.index (physicaldevice)
                debugprint ("   Physical device %d is the same printer" % i)
                self.devices[i].add_device (device)
                debugprint ("   New physical device %s is same as physical device %d: %s" %
                            (repr(physicaldevice), i, repr(self.devices[i])))
                debugprint ("   Joining devices")
            except ValueError:
                self.devices.append (physicaldevice)
                newdevices.append (physicaldevice)
                debugprint ("   Physical device %s is a completely new device" % repr(physicaldevice))

        self.devices.sort()
        if current_uri:
            current_device = PhysicalDevice (current)
            try:
                i = self.devices.index (current_device)
                self.devices[i].add_device (current)
                current_device = self.devices[i]
            except ValueError:
                self.devices.append (current_device)
                newdevices.append (current_device)
        else:
            current_device = None

        model = self.tvNPDevices.get_model ()

        dnssd_iter = self.devices_dnssd_iter
        legacy_iter = self.devices_legacy_iter
        find_nw_iter = self.devices_find_nw_iter
        for newdevice in newdevices:
            device = None
            try:
                i = self.devices.index (newdevice)
                device = self.devices[i]
            except ValueError:
                debugprint("ERROR: Cannot identify new physical device with its entry in the device list (%s)" %
                           repr(newdevice))
                continue
            devs = device.get_devices ()
            network = devs[0].device_class == 'network'
            if network and dnssdresolve.is_ipp_over_usb_device(devs[0]):
                network = False
            info = device.get_info ()
            if device == current_device:
                info += _(" (Current)")
            row=[info, device, False]
            if network:
                # Classify as DNS-SD or Legacy
                classification = _classify_network_device(devs[0], device)
                if classification == 'DNS_SD':
                    parent_iter = dnssd_iter
                else:
                    parent_iter = legacy_iter
                if devs[0].uri != devs[0].type:
                    # Show discovered network printers as selectable top-level devices.
                    iter = model.append (parent_iter, row=row)
                    if device == current_device:
                        network_path = model.get_path(parent_iter)
                        child_path = model.get_path(iter)
                        self.tvNPDevices.expand_row(network_path, False)

                        def _select_ipp_device(tv, path):
                            tv.scroll_to_cell(path, None, True, 0.5, 0.0)
                            col = tv.get_column(0)
                            tv.set_cursor(path, col, False)
                            return False
                        GLib.idle_add(_select_ipp_device,
                                     self.tvNPDevices, child_path)
                else:
                    # Just a method of finding one.
                    iter = model.append (parent_iter, row=row)
            else:
                # Insert this local device in order.
                # We need to insert before the network categories
                # Find the first network category iterator
                first_network_iter = dnssd_iter
                iter = model.get_iter_first ()
                while iter and model.get_path(iter) != model.get_path(first_network_iter):
                    physdev = model.get_value (iter, 1)
                    if physdev > device:
                        break
                    iter = model.iter_next (iter)

                iter = model.insert_before (None, iter, row=row)

            if device == current_device or dnssdresolve.is_ipp_over_usb_device(devs[0]):
                device_select_path = model.get_path (iter)
                self.tvNPDevices.scroll_to_cell (device_select_path,
                                                 row_align=0.5)
                column = self.tvNPDevices.get_column (0)
                self.tvNPDevices.set_cursor (device_select_path, column, False)

        # Add empty-state placeholder for network categories that have no printers
        for cat_iter in (dnssd_iter, legacy_iter):
            child_iter = model.iter_children(cat_iter)
            while child_iter:
                child_text = model.get_value(child_iter, 0)
                if child_text == _("Searching..."):
                    model.remove(child_iter)
                    break
                child_iter = model.iter_next(child_iter)

            if model.iter_n_children(cat_iter) == 0:
                model.append(cat_iter, row=[_("No network printers found"), None, False])

        connection_select_path = 0
        if current_uri:
            model = self.tvNPDeviceURIs.get_model ()
            iter = model.get_iter_first ()
            i = 0
            while iter:
                dev = model.get_value (iter, 1)
                if current_uri == dev.uri:
                    connection_select_path = i
                    break

                iter = model.iter_next (iter)
                i += 1
        elif not self.device_selected:
            # Select the device.
            column = self.tvNPDevices.get_column (0)
            self.tvNPDevices.set_cursor (Gtk.TreePath(), column, False)

            # Select the connection.
            column = self.tvNPDeviceURIs.get_column (0)
            self.tvNPDeviceURIs.set_cursor (connection_select_path, column, False)

    ## SMB browsing

    def install_python3_smbc_if_needed (self):
        global PYSMB_AVAILABLE
        global pysmb # Make the import of pysmb globally available
        # Does the SMB client library  need to be installed?
        if PYSMB_AVAILABLE:
            return True

        debugprint ("No SMB client library present so attempting install")

        try:
            pk = installpackage.PackageKit ()
            # The following call means a blocking, synchronous, D-Bus call
            pk.InstallPackageName (0, 0, "python3-smbc")
        except DBusException as e:
            debugprint ("Error during installation/setup of SMB client.")
            debugprint("{}".format(e))
            return False

        try:
            import pysmb
            PYSMB_AVAILABLE=True
        except ModuleNotFoundError as e:
            debugprint ("SMB client setup failed.")
            debugprint("{}".format(e))
            return False

        debugprint ("SMB client successfully installed and set up.")

        return True

    def browse_smb_hosts(self):
        """Initialise the SMB tree store."""
        store = self.smb_store
        store.clear ()
        busy(self.SMBBrowseDialog)
        class X:
            pass
        dummy = X()
        dummy.smbc_type = pysmb.smbc.PRINTER_SHARE
        dummy.name = _('Scanning...')
        dummy.comment = ''
        store.append(None, [dummy])
        while Gtk.events_pending ():
            Gtk.main_iteration ()

        debug = 0
        if get_debugging ():
            debug = 10
        smbc_auth = pysmb.AuthContext (self.SMBBrowseDialog)
        ctx = pysmb.smbc.Context (debug=debug,
                                  auth_fn=smbc_auth.callback)
        entries = None
        try:
            while smbc_auth.perform_authentication () > 0:
                try:
                    entries = ctx.opendir ("smb://").getdents ()
                except Exception as e:
                    smbc_auth.failed (e)
        except RuntimeError as e:
            (e, s) = e.args
            if e != errno.ENOENT:
                debugprint ("Runtime error: %s" % repr ((e, s)))
        except:
            nonfatalException ()

        store.clear ()
        if entries:
            for entry in entries:
                if entry.smbc_type in [pysmb.smbc.WORKGROUP,
                                       pysmb.smbc.SERVER]:
                    iter = store.append (None, [entry])
                    i = store.append (iter)

        specified_uri = SMBURI (uri=self.entSMBURI.get_text ())
        (group, host, share, user, password) = specified_uri.separate ()
        if len (host) > 0:
            # The user has specified a server before clicking Browse.
            # Append the server as a top-level entry.
            class FakeEntry:
                pass
            toplevel = FakeEntry ()
            toplevel.smbc_type = pysmb.smbc.SERVER
            toplevel.name = host
            toplevel.comment = ''
            iter = store.append (None, [toplevel])
            i = store.append (iter)

            # Now expand it.
            path = store.get_path (iter)
            self.tvSMBBrowser.expand_row (path, 0)

        ready(self.SMBBrowseDialog)

        if store.get_iter_first () is None:
            self.SMBBrowseDialog.hide ()
            show_info_dialog (_("No Print Shares"),
                              _("There were no print shares found.  "
                                "Please check that the Samba service is "
                                "marked as trusted in your firewall "
                                "configuration."),
                              parent=self.NewPrinterWindow)

    def smb_select_function (self, selection, model, path, path_selected, data):
        """Don't allow this path to be selected unless it is a leaf."""
        iter = self.smb_store.get_iter (path)
        return not self.smb_store.iter_has_child (iter)

    def smbbrowser_cell_share (self, column, cell, model, iter, data):
        entry = model.get_value (iter, 0)
        share = ''
        if entry is not None:
            share = entry.name
        cell.set_property ('text', share)

    def smbbrowser_cell_comment (self, column, cell, model, iter, data):
        entry = model.get_value (iter, 0)
        comment = ''
        if entry is not None:
            comment = entry.comment
        cell.set_property ('text', comment)

    def on_tvSMBBrowser_row_activated (self, view, path, column):
        """Handle double-clicks in the SMB tree view."""
        store = self.smb_store
        iter = store.get_iter (path)
        entry = store.get_value (iter, 0)
        if entry and entry.smbc_type == pysmb.smbc.PRINTER_SHARE:
            # This is a share, not a host.
            self.btnSMBBrowseOk.clicked ()
            return

        if view.row_expanded (path):
            view.collapse_row (path)
        else:
            self.on_tvSMBBrowser_row_expanded (view, iter, path)

    def on_tvSMBBrowser_row_expanded (self, view, iter, path):
        """Handler for expanding a row in the SMB tree view."""
        model = view.get_model ()
        entry = model.get_value (iter, 0)
        if entry is None:
            return

        if entry.smbc_type == pysmb.smbc.WORKGROUP:
            # Workgroup
            # Be careful though: if there is a server with the
            # same name as the workgroup we will get a list of its
            # shares, not the workgroup's servers.
            try:
                if self.expanding_row:
                    return
            except:
                self.expanding_row = 1

            busy (self.SMBBrowseDialog)
            uri = "smb://%s/" % entry.name
            debug = 0
            if get_debugging ():
                debug = 10
            smbc_auth = pysmb.AuthContext (self.SMBBrowseDialog)
            ctx = pysmb.smbc.Context (debug=debug,
                                      auth_fn=smbc_auth.callback)
            entries = []
            try:
                while smbc_auth.perform_authentication () > 0:
                    try:
                        entries = ctx.opendir (uri).getdents ()
                    except Exception as e:
                        smbc_auth.failed (e)
            except RuntimeError as e:
                (e, s) = e.args
                if e != errno.ENOENT:
                    debugprint ("Runtime error: %s" % repr ((e, s)))
            except:
                nonfatalException()

            while model.iter_has_child (iter):
                i = model.iter_nth_child (iter, 0)
                model.remove (i)

            for entry in entries:
                if entry.smbc_type in [pysmb.smbc.SERVER,
                                       pysmb.smbc.PRINTER_SHARE]:
                    i = model.append (iter, [entry])
                if entry.smbc_type == pysmb.smbc.SERVER:
                    n = model.append (i)

            view.expand_row (path, 0)
            del self.expanding_row
            ready (self.SMBBrowseDialog)

        elif entry.smbc_type == pysmb.smbc.SERVER:
            # Server
            try:
                if self.expanding_row:
                    return
            except:
                self.expanding_row = 1

            busy (self.SMBBrowseDialog)
            uri = "smb://%s/" % entry.name
            debug = 0
            if get_debugging ():
                debug = 10
            smbc_auth = pysmb.AuthContext (self.SMBBrowseDialog)
            ctx = pysmb.smbc.Context (debug=debug,
                                      auth_fn=smbc_auth.callback)
            shares = []
            try:
                while smbc_auth.perform_authentication () > 0:
                    try:
                        shares = ctx.opendir (uri).getdents ()
                    except Exception as e:
                        smbc_auth.failed (e)
            except RuntimeError as e:
                (e, s) = e.args
                if e != errno.EACCES and e != errno.EPERM:
                    debugprint ("Runtime error: %s" % repr ((e, s)))
            except:
                nonfatalException()

            while model.iter_has_child (iter):
                i = model.iter_nth_child (iter, 0)
                model.remove (i)

            for share in shares:
                if share.smbc_type == pysmb.smbc.PRINTER_SHARE:
                    i = model.append (iter, [share])
                    debugprint (repr (share))

            view.expand_row (path, 0)
            del self.expanding_row
            ready (self.SMBBrowseDialog)

    def set_btnSMBVerify_sensitivity (self, on):
        self.btnSMBVerify.set_sensitive (on)
        if not PYSMB_AVAILABLE or not on:
            self.btnSMBVerify.set_tooltip_text (_("Verification requires the "
                                                  "%s module") % "pysmbc")

    def on_entSMBURI_changed (self, ent):
        allowed_chars = string.ascii_letters+string.digits+'_-./:%[]@'
        self.entry_changed(ent, allowed_chars)
        uri = ent.get_text ()
        (group, host, share, user, password) = SMBURI (uri=uri).separate ()
        if user:
            self.entSMBUsername.set_text (user)
        if password:
            self.entSMBPassword.set_text (password)
        if user or password:
            uri = SMBURI (group=group, host=host, share=share).get_uri ()
            ent.set_text(uri)
            self.rbtnSMBAuthSet.set_active(True)
        elif self.entSMBUsername.get_text () == '':
            self.rbtnSMBAuthPrompt.set_active(True)

        self.set_btnSMBVerify_sensitivity (bool(uri))
        self.setNPButtons ()

    def on_tvSMBBrowser_cursor_changed(self, widget):
        selection = self.tvSMBBrowser.get_selection()
        if selection is None:
            return

        store, iter = selection.get_selected()
        is_share = False
        if iter:
            entry = store.get_value (iter, 0)
            if entry:
                is_share = entry.smbc_type == pysmb.smbc.PRINTER_SHARE

        self.btnSMBBrowseOk.set_sensitive(iter is not None and is_share)

    def on_btnSMBBrowse_clicked(self, button):
        """Check whether the needed SMB client library is available and"""
        """install it if needed"""
        if not self.install_python3_smbc_if_needed():
            return

        self.btnSMBBrowseOk.set_sensitive(False)

        try:
            # Note: we do the browsing from *this* machine, regardless
            # of which CUPS server we are connected to.
            f = firewallsettings.FirewallD ()
            if not f.running:
                f = firewallsettings.SystemConfigFirewall ()
            allowed = f.check_samba_client_allowed ()
            secondary_text = TEXT_adjust_firewall + "\n\n"
            if not allowed:
                dialog = Gtk.MessageDialog (parent=self.NewPrinterWindow,
                                            modal=True, destroy_with_parent=True,
                                            message_type=Gtk.MessageType.QUESTION,
                                            buttons=Gtk.ButtonsType.NONE,
                                            text=_("Adjust Firewall"))
                secondary_text += ("- " +
                                   _("Allow all incoming SMB/CIFS "
                                     "browse packets"))
                dialog.format_secondary_markup (secondary_text)
                dialog.add_buttons (_("Do It Later"), Gtk.ResponseType.NO,
                                    _("Adjust Firewall"), Gtk.ResponseType.YES)
                response = dialog.run ()
                dialog.destroy ()

                if response == Gtk.ResponseType.YES:
                    f.add_service (firewallsettings.SAMBA_CLIENT_SERVICE)
                    f.write ()
        except (dbus.DBusException, Exception):
            nonfatalException ()

        self.SMBBrowseDialog.show()
        self.browse_smb_hosts()

    def on_btnSMBBrowseOk_clicked(self, button):
        store, iter = self.tvSMBBrowser.get_selection().get_selected()
        is_share = False
        if iter:
            entry = store.get_value (iter, 0)
            if entry:
                is_share = entry.smbc_type == pysmb.smbc.PRINTER_SHARE

        if not iter or not is_share:
            self.SMBBrowseDialog.hide()
            return

        parent_iter = store.iter_parent (iter)
        domain_iter = store.iter_parent (parent_iter)
        share = store.get_value (iter, 0)
        host = store.get_value (parent_iter, 0)
        if domain_iter:
            group = store.get_value (domain_iter, 0).name
        else:
            group = ''
        uri = SMBURI (group=group,
                      host=host.name,
                      share=share.name).get_uri ()

        self.entSMBUsername.set_text ('')
        self.entSMBPassword.set_text ('')
        self.entSMBURI.set_text (uri)

        self.SMBBrowseDialog.hide()

    def on_btnSMBBrowseCancel_clicked(self, widget, *args):
        self.SMBBrowseDialog.hide()

    def on_btnSMBBrowseRefresh_clicked(self, button):
        self.browse_smb_hosts()

    def on_rbtnSMBAuthSet_toggled(self, widget):
        self.tblSMBAuth.set_sensitive(widget.get_active())

    def on_btnSMBVerify_clicked(self, button):
        """Check whether the needed SMB client library is available and"""
        """install it if needed"""
        if not self.install_python3_smbc_if_needed():
            return

        uri = self.entSMBURI.get_text ()
        (group, host, share, u, p) = SMBURI (uri=uri).separate ()
        user = ''
        passwd = ''
        reason = None
        auth_set = self.rbtnSMBAuthSet.get_active()
        if auth_set:
            user = self.entSMBUsername.get_text ()
            passwd = self.entSMBPassword.get_text ()

        accessible = False
        canceled = False
        busy (self.NewPrinterWindow)
        try:
            debug = 0
            if get_debugging ():
                debug = 10

            if auth_set:
                # No prompting.
                def do_auth (svr, shr, wg, un, pw):
                    return (group, user, passwd)
                ctx = pysmb.smbc.Context (debug=debug, auth_fn=do_auth)
                try:
                    ctx.optionUseKerberos = True
                except AttributeError:
                    # requires pysmbc >= 1.0.12
                    pass

                f = ctx.open ("smb://%s/%s" % (host, share),
                              os.O_RDWR, 0o777)
                accessible = True
            else:
                # May need to prompt.
                smbc_auth = pysmb.AuthContext (self.NewPrinterWindow,
                                               workgroup=group,
                                               user=user,
                                               passwd=passwd)
                ctx = pysmb.smbc.Context (debug=debug,
                                          auth_fn=smbc_auth.callback)
                while smbc_auth.perform_authentication () > 0:
                    try:
                        f = ctx.open ("smb://%s/%s" % (host, share),
                                      os.O_RDWR, 0o777)
                        accessible = True
                    except Exception as e:
                        smbc_auth.failed (e)

                if not accessible:
                    canceled = True
        except RuntimeError as e:
            (e, s) = e.args
            debugprint ("Error accessing share: %s" % repr ((e, s)))
            reason = s
        except:
            nonfatalException()
        ready (self.NewPrinterWindow)

        if accessible:
            show_info_dialog (_("Print Share Verified"),
                              _("This print share is accessible."),
                              parent=self.NewPrinterWindow)
            return

        if not canceled:
            text = _("This print share is not accessible.")
            if reason:
                text = reason
            show_error_dialog (_("Print Share Inaccessible"), text,
                               parent=self.NewPrinterWindow)

    def entry_changed(self, entry, allowed_chars):
        "Remove all chars from entry's text that are not in allowed_chars."
        origtext = entry.get_text()
        new_text = origtext
        for char in origtext:
            if char not in allowed_chars:
                new_text = new_text.replace(char, "")
                debugprint ("removed disallowed character %s" % repr (char))
        if origtext!=new_text:
            entry.set_text(new_text)

    def on_entNPTDevice_changed(self, ent):
        allowed_chars = string.ascii_letters+string.digits+'_-./:%[]()@?=&+'
        self.entry_changed(ent, allowed_chars)
        self.setNPButtons()

    def on_entNPTJetDirectHostname_changed(self, ent):
        allowed_chars = string.ascii_letters+string.digits+'_-.:%[]'
        self.entry_changed(ent, allowed_chars)
        self.setNPButtons()

    def on_entNPTJetDirectPort_changed(self, ent):
        self.entry_changed(ent, string.digits)
        self.setNPButtons()

    def on_expNPDeviceURIs_expanded (self, widget, UNUSED):
        # When the expanded is not expanded we want its packing to be
        # 'expand = false' so that it aligns at the bottom (it packs
        # to the end of its vbox).  But when it is expanded we'd like
        # it to expand with the window.
        #
        # Adjust its 'expand' packing state depending on whether the
        # widget is expanded.

        parent = widget.get_parent ()
        (expand, fill,
         padding, pack_type) = parent.query_child_packing (widget)
        expand = widget.get_expanded ()
        parent.set_child_packing (widget, expand, fill,
                                  padding, pack_type)

    def device_row_separator_fn (self, model, iter, data):
        return model.get_value (iter, 2)

    def device_cell_data_func (self, column, cell, model, iter, data):
        physicaldevice = model.get_value (iter, 1)
        if physicaldevice is None and model.iter_parent (iter) is not None:
            text = model.get_value (iter, 0)
            if text == _("No network printers found"):
                cell.set_property ('style', Pango.Style.NORMAL)
                cell.set_property ('foreground', '#888888')
                cell.set_property ('xpad', 0)
            else:
                cell.set_property ('style', Pango.Style.NORMAL)
                cell.set_property ('foreground', None)
                cell.set_property ('xpad', 2)
        else:
            cell.set_property ('style', Pango.Style.NORMAL)
            cell.set_property ('foreground', None)
            cell.set_property ('xpad', 2)

    def device_row_activated (self, view, path, column):
        if view.row_expanded (path):
            view.collapse_row (path)
        else:
            view.expand_row (path, False)

    def _get_firewall (self):
        firewall = firewallsettings.FirewallD ()
        if not firewall.running:
            firewall = firewallsettings.SystemConfigFirewall ()
        return firewall

    def check_firewall (self):
        view = self.tvNPDevices
        model = view.get_model ()
        if not model:
            return

        dnssd_path = model.get_path (self.devices_dnssd_iter)
        legacy_path = model.get_path (self.devices_legacy_iter)
        if not (view.row_expanded (dnssd_path) or view.row_expanded (legacy_path)):
            # Neither 'Network Printer (DNS-SD)' nor 'Network Printer (Legacy)' expanded
            return

        if self.firewall is not None:
            # Already checked
            return

        if getattr(self, 'fetchDevices_conn', None) is not None or getattr(self, 'printer_finder', None) is not None:
            # Still discovering devices?
            debugprint ("Skipping firewall adjustment: "
                        "discovery in progress")
            return

        # Any network printers found?
        for physdev in self.devices:
            for device in physdev.get_devices ():
                if (device.device_class == 'network' and
                    device.uri != device.type):
                    debugprint ("Skipping firewall adjustment: "
                                "network printers found")
                    return

        # If not, ask about the firewall
        try:
            if (self._host == 'localhost' or
                self._host[0] == '/'):
                firewall = self.firewall = self._get_firewall ()

                def reply (data):
                    if self.firewall is firewall:
                        self.on_firewall_read (data)

                debugprint ("Examining firewall")
                firewall.read (reply_handler=reply)
        except (dbus.DBusException, Exception):
            nonfatalException ()

    def device_row_expanded (self, view, iter, path):
        model = view.get_model ()
        if not model or not iter:
            return

        dnssd_path = model.get_path (self.devices_dnssd_iter)
        legacy_path = model.get_path (self.devices_legacy_iter)
        if path == dnssd_path or path == legacy_path:
            self.check_firewall ()

    def device_select_function (self, selection, model, path, *UNUSED):
        """
        Allow this path to be selected as long as there
        is a device associated with it.  Otherwise, expand or collapse it.
        """
        model = self.tvNPDevices.get_model ()
        iter = model.get_iter (path)
        if model.get_value (iter, 1) is not None:
            return True

        self.device_row_activated (self.tvNPDevices, path, None)
        return False

    def device_uri_cell_data_func(self, column, cell, model, iter, data):
        device = model.get_value(iter, 1) if model.get_n_columns() > 1 else None
        unavailable = bool(device and getattr(device, '_legacy_usb_unavailable', False))
        cell.set_property('sensitive', not unavailable)

    def device_uri_select_function(self, selection, model, path, *UNUSED):
        if model and model.get_n_columns() > 1:
            iter = model.get_iter(path)
            device = model.get_value(iter, 1)
            if getattr(device, '_legacy_usb_unavailable', False):
                self._show_legacy_usb_unavailable_hint(path)
                return False
        return True

    def on_NPDeviceURIs_query_tooltip(self, tv, x, y, keyboard_mode, tooltip):
        if keyboard_mode:
            path = tv.get_cursor()[0]
            if path is None:
                return False
        else:
            bin_x, bin_y = tv.convert_widget_to_bin_window_coords(x, y)
            ret = tv.get_path_at_pos(bin_x, bin_y)
            if ret is None:
                return False
            path = ret[0]

        model = tv.get_model()
        if not model or model.get_n_columns() <= 1:
            return False
        iter = model.get_iter(path)
        device = model.get_value(iter, 1)
        if getattr(device, '_legacy_usb_unavailable', False):
            tooltip.set_text(TEXT_legacy_usb_unavailable_hint)
            return True
        return False

    def _show_legacy_usb_unavailable_hint(self, path=None):
        tv = getattr(self, 'tvNPDeviceURIs', None)
        if not isinstance(tv, Gtk.Widget) or not tv.get_realized() or not tv.get_mapped():
            return

        popover = getattr(self, '_legacy_usb_popover', None)
        if popover is None:
            popover = Gtk.Popover.new(tv)
            popover.set_modal(False)
            popover.set_position(Gtk.PositionType.BOTTOM)
            label = Gtk.Label(label=TEXT_legacy_usb_unavailable_hint)
            label.set_line_wrap(True)
            label.set_max_width_chars(45)
            label.set_margin_start(10)
            label.set_margin_end(10)
            label.set_margin_top(8)
            label.set_margin_bottom(8)
            label.show()
            popover.add(label)
            self._legacy_usb_popover = popover

        if path is not None:
            column = tv.get_column(0)
            rect = tv.get_cell_area(path, column)
            if rect.width > 0 and rect.height > 0:
                wx, wy = tv.convert_bin_window_to_widget_coords(rect.x, rect.y)
                rect.x = wx
                rect.y = wy
                popover.set_pointing_to(rect)

        popover.popup()

    def _restore_ipp_over_usb_selection(self, model):
        column = self.tvNPDeviceURIs.get_column(0)
        model_iter = model.get_iter_first()
        while model_iter:
            dev = model.get_value(model_iter, 1)
            if dnssdresolve.is_ipp_over_usb_device(dev):
                self.tvNPDeviceURIs.set_cursor(model.get_path(model_iter), column, False)
                return
            model_iter = model.iter_next(model_iter)
        self.tvNPDeviceURIs.set_cursor(Gtk.TreePath(0), column, False)

    def on_tvNPDevices_cursor_changed(self, widget):
        # Reset previous driver search result
        self.installed_driver_files = []
        self.searchedfordriverpackages = False
        self.founddownloadabledrivers = False
        self.founddownloadableppd = False
        self.downloadable_printers = []
        self._cached_driverless_ppd = None
        self._cached_driverless_ppd_name = None

        self.device_selected += 1
        path, column = widget.get_cursor ()
        if path is None:
            return

        model = widget.get_model ()
        iter = model.get_iter (path)
        physicaldevice = model.get_value (iter, 1)
        if physicaldevice is None:
            return
        if getattr(self, '_legacy_usb_popover', None) is not None:
            self._legacy_usb_popover.popdown()
        self.physicaldevice = physicaldevice
        show_uris = True
        for device in physicaldevice.get_devices ():
            protocol = PhysicalDevice._protocol_from_uri (device.uri)
            if protocol in ('ipp', 'ipps', 'lpd', 'socket'):
                canonical_uri = PhysicalDevice._canonical_uri (device.uri)
                device.uri = canonical_uri
                device.type = protocol

            if device.type == "parallel":
                device.menuentry = _("Parallel Port")
            elif device.type == "serial":
                device.menuentry = _("Serial Port")
            elif device.type == "usb":
                if (hasattr(device, "uri") and
                    device.uri.lower().find("fax") > -1):
                    device.menuentry = _("Fax") + " - " + _("USB")
                else:
                    device.menuentry = _("USB")
            elif device.type == "bluetooth":
                device.menuentry = _("Bluetooth")
            elif device.type == "hp":
                device.menuentry = _("HP Linux Imaging and Printing (HPLIP)")
            elif device.type == "hpfax":
                device.menuentry = _("Fax") + " - " + \
                    _("HP Linux Imaging and Printing (HPLIP)")
            elif device.type == "hal":
                device.menuentry = _("Hardware Abstraction Layer (HAL)")
            elif device.type == "socket":
                device.menuentry = _("AppSocket/HP JetDirect")
            elif device.type == "lpd":
                (scheme, rest) = urllib.parse.splittype (device.uri)
                (hostport, rest) = urllib.parse.splithost (rest)
                (queue, rest) = urllib.parse.splitquery (rest)
                if queue and queue.startswith('/'):
                    queue = queue[1:]

                if queue:
                    device.menuentry = (_("LPD/LPR (queue %s)")
                                        % queue)
                else:
                    device.menuentry = _("LPD/LPR (queue \"\")")

            elif device.type == "smb":
                device.menuentry = _("Windows Printer via SAMBA")
            elif device.type == "ipp" or device.type == "ipps":
                (scheme, rest) = urllib.parse.splittype (device.uri)
                (hostport, rest) = urllib.parse.splithost (rest)
                (queue, rest) = urllib.parse.splitquery (rest)
                if queue != '':
                    if queue[0] == '/':
                        queue = queue[1:]
                    if queue.startswith("printers/"):
                        queue = queue[9:]
                if 'driverless' in device.info:
                    device.driverless = True

                is_usb = dnssdresolve.is_ipp_over_usb_device (device)

                if is_usb:
                    conn_type = _("IPP over USB")
                elif (device.type == "ipps" or scheme == "ipps"):
                    conn_type = _("IPP with TLS security (recommended)")
                else:
                    conn_type = _("IPP")

                if queue != '':
                    device.menuentry = "%s (%s)" % (conn_type, queue)
                else:
                    device.menuentry = conn_type
            elif device.type == "http" or device.type == "https":
                device.menuentry = _("HTTP")
            elif device.type == "dnssd" or device.type == "mdns":
                (scheme, rest) = urllib.parse.splittype (device.uri)
                (name, rest) = urllib.parse.splithost (rest)
                (cupsqueue, rest) = urllib.parse.splitquery (rest)
                if cupsqueue != '' and cupsqueue[0] == '/':
                    cupsqueue = cupsqueue[1:]
                if cupsqueue == 'cups':
                    device.menuentry = _("Remote CUPS printer via DNS-SD")
                    if device.info != '':
                        device.menuentry += " (%s)" % device.info
                else:
                    device.menuentry = _("Network printer via DNS-SD")
            else:
                show_uris = False
                device.menuentry = device.uri

        model = Gtk.ListStore (str,                    # URI description
                               GObject.TYPE_PYOBJECT)  # cupshelpers.Device
        self.tvNPDeviceURIs.set_model (model)

        # If this is a network device, check whether HPLIP can drive it.
        if getattr (physicaldevice, 'checked_hplip', None) != True:
            hp_drivable = False
            hp_scannable = False
            is_network = False
            remotecups = False
            host = None
            device_dict = { 'device-class': 'network' }
            if physicaldevice._network_host:
                host = physicaldevice._network_host
            for device in physicaldevice.get_devices ():
                if device.type == "hp":
                    # We already know that HPLIP can drive this device.
                    hp_drivable = True

                    # But can we scan using it?
                    if self.get_hplip_scan_type_for_uri (device.uri):
                        hp_scannable = True

                    break
                elif device.type in ["socket", "lpd", "ipp", "dnssd", "mdns"]:
                    # This is a network printer.
                    if host is None and device.type in ["socket", "lpd", "ipp"]:
                        (scheme, rest) = urllib.parse.splittype (device.uri)
                        (hostport, rest) = urllib.parse.splithost (rest)
                        if hostport is not None:
                            (host, port) = urllib.parse.splitport (hostport)
                    if host:
                        is_network = True
                        remotecups = ((device.uri.startswith('dnssd:') or \
                                       device.uri.startswith('mdns:')) and \
                                      device.uri.endswith('/cups'))
                        if (not device.make_and_model or \
                            device.make_and_model == "Unknown") and not \
                           remotecups:
                            self.getNetworkPrinterMakeModel(host=host,
                                                            device=device)
                        device_dict['device-info'] = device.info
                        device_dict['device-make-and-model'] = (device.
                                                                make_and_model)
                        device_dict['device-id'] = device.id
                        device_dict['device-location'] = device.location

            if not hp_drivable and is_network and not remotecups and \
               (not device.make_and_model or \
                device.make_and_model == "Unknown" or \
                device.make_and_model.lower ().startswith ("hp") or \
                device.make_and_model.lower ().startswith ("hewlett")):
                if (hasattr (physicaldevice, "dnssd_hostname") and \
                    physicaldevice.dnssd_hostname):
                    hpliphost = physicaldevice.dnssd_hostname
                else:
                    hpliphost = host
                hplipuri = self.get_hplip_uri_for_network_printer (hpliphost,
                                                                   "print")
                if hplipuri:
                    dev = cupshelpers.Device (hplipuri, **device_dict)
                    dev.menuentry = "HP Linux Imaging and Printing (HPLIP)"
                    physicaldevice.add_device (dev)

                    # Can we scan using this device?
                    if self.get_hplip_scan_type_for_uri (device.uri):
                        hp_scannable = True

                    # Now check to see if we can also send faxes using
                    # this device.
                    faxuri = self.get_hplip_uri_for_network_printer (hpliphost,
                                                                     "fax")
                    if faxuri:
                        faxdevid = self.get_hpfax_device_id (faxuri)
                        device_dict['device-id'] = faxdevid
                        device_dict['device-info'] = _("Fax")
                        faxdev = cupshelpers.Device (faxuri, **device_dict)
                        faxdev.menuentry = _("Fax") + " - " + \
                            "HP Linux Imaging and Printing (HPLIP)"
                        physicaldevice.add_device (faxdev)

            if hp_scannable:
                physicaldevice.hp_scannable = True
            physicaldevice.checked_hplip = True

        device.hp_scannable = getattr (physicaldevice, 'hp_scannable', None)

        # Fill the list of connections for this device.
        # First, collect all devices and determine connection types
        devices_list = physicaldevice.get_devices()
        ipp_over_usb_devices = []
        legacy_usb_devices = []
        other_devices = []

        for device in devices_list:
            if device.type == "usb" and not dnssdresolve.is_ipp_over_usb_device(device):
                # Legacy USB connection
                legacy_usb_devices.append(device)
            elif dnssdresolve.is_ipp_over_usb_device(device):
                # IPP-over-USB connection
                ipp_over_usb_devices.append(device)
            else:
                other_devices.append(device)

        if not ipp_over_usb_devices and legacy_usb_devices:
            for usb_dev in legacy_usb_devices:
                sn = getattr(physicaldevice, 'sn', None) or dnssdresolve._device_serial(usb_dev) or None
                disabled_info = ippusb.get_disabled_device(device_uri=usb_dev.uri, sn=sn)
                if disabled_info:
                    mdl = disabled_info.get("usb_MDL") or usb_dev.info or "printer"
                    mfg = disabled_info.get("usb_MFG") or ""
                    dev_dict = {
                        'device-class': 'network',
                        'device-info': usb_dev.info or mdl,
                        'device-make-and-model': usb_dev.make_and_model or f"{mfg} {mdl}".strip(),
                        'device-id': getattr(usb_dev, 'id', ''),
                        'device-location': getattr(usb_dev, 'location', ''),
                    }
                    placeholder = cupshelpers.Device(
                        f"ipp://{urllib.parse.quote(mdl)}%20(USB)._ipp._tcp.local/",
                        **dev_dict
                    )
                    placeholder.type = "ipp"
                    placeholder.menuentry = _("IPP over USB")
                    placeholder.is_ipp_over_usb = True
                    placeholder._disabled_ipp_usb = True
                    placeholder._legacy_usb_device = usb_dev
                    if sn:
                        placeholder.id_dict['SN'] = sn
                    ipp_over_usb_devices.append(placeholder)
                    show_uris = True
                    break
        elif ipp_over_usb_devices and not legacy_usb_devices:
            for ipp_dev in ipp_over_usb_devices:
                sn = getattr(physicaldevice, 'sn', None) or dnssdresolve._device_serial(ipp_dev) or None
                mfg = getattr(physicaldevice, 'mfg', None) or (ipp_dev.id_dict.get('MFG', '') if hasattr(ipp_dev, 'id_dict') else '')
                mdl = getattr(physicaldevice, 'mdl', None) or (ipp_dev.id_dict.get('MDL', '') if hasattr(ipp_dev, 'id_dict') else '')
                active_info = ippusb.get_active_device(sn=sn, mfg=mfg, mdl=mdl)
                if active_info and active_info.get("usb_URI"):
                    usb_dev = cupshelpers.Device(
                        active_info["usb_URI"],
                        **{
                            'device-class': 'direct',
                            'device-info': ipp_dev.info or active_info.get("usb_MDL", ""),
                            'device-make-and-model': ipp_dev.make_and_model or f"{active_info.get('usb_MFG', '')} {active_info.get('usb_MDL', '')}".strip(),
                            'device-id': getattr(ipp_dev, 'id', ''),
                            'device-location': getattr(ipp_dev, 'location', ''),
                        }
                    )
                    usb_dev.type = "usb"
                    usb_dev.menuentry = _("USB")
                    if sn:
                        usb_dev.id_dict['SN'] = sn
                    legacy_usb_devices.append(usb_dev)
                    show_uris = True
                    break
            if not legacy_usb_devices and ippusb.get_control_api_status() == ippusb.STATUS_UNSUPPORTED:
                ipp_dev = ipp_over_usb_devices[0]
                usb_dev = cupshelpers.Device(
                    "usb://",
                    **{
                        'device-class': 'direct',
                        'device-info': getattr(ipp_dev, 'info', ''),
                        'device-make-and-model': getattr(ipp_dev, 'make_and_model', ''),
                        'device-id': getattr(ipp_dev, 'id', ''),
                        'device-location': getattr(ipp_dev, 'location', ''),
                    }
                )
                usb_dev.type = "usb"
                usb_dev.menuentry = _("USB")
                usb_dev._legacy_usb_unavailable = True
                legacy_usb_devices.append(usb_dev)
                show_uris = True
        elif (ipp_over_usb_devices and legacy_usb_devices and
              ippusb.get_control_api_status() == ippusb.STATUS_UNSUPPORTED):
            for usb_dev in legacy_usb_devices:
                usb_dev._legacy_usb_unavailable = True

        # Build the ordered list: IPP over USB first, then USB, then others
        ipp_over_usb_devices = sorted (ipp_over_usb_devices, key=_device_connection_sort_key)
        other_devices = sorted (other_devices, key=_device_connection_sort_key)
        ordered_devices = ipp_over_usb_devices + legacy_usb_devices + other_devices

        # Track if we have both IPP-over-USB and legacy USB
        has_ipp_over_usb = len(ipp_over_usb_devices) > 0
        has_legacy_usb = any(
            not getattr(d, '_legacy_usb_unavailable', False)
            for d in legacy_usb_devices
        )
        self._physicaldevice_has_both_connections = has_ipp_over_usb and has_legacy_usb

        n = 0
        for device in ordered_devices:
            model.append ((device.menuentry, device))
            n += 1

        # Select IPP-over-USB by default if available, otherwise first item
        column = self.tvNPDeviceURIs.get_column (0)
        self.tvNPDeviceURIs.set_cursor (Gtk.TreePath(0), column, False)

        if show_uris:
            self.expNPDeviceURIs.show_all ()
        else:
            self.expNPDeviceURIs.hide ()

    def on_tvNPDeviceURIs_cursor_changed(self, widget):
        path, column = widget.get_cursor ()
        if path is None:
            return

        model = widget.get_model ()
        iter = model.get_iter (path)
        device = model.get_value(iter, 1)
        if getattr(device, '_legacy_usb_unavailable', False):
            self._show_legacy_usb_unavailable_hint(path)
            self._restore_ipp_over_usb_selection(model)
            return

        previous_device = getattr(self, 'device', None)
        selection_changed = (
            previous_device is None or
            getattr(previous_device, 'uri', None) != getattr(device, 'uri', None))

        is_selecting_legacy_usb = (
            device.type == "usb" and
            not dnssdresolve.is_ipp_over_usb_device(device) and
            getattr(self, '_physicaldevice_has_both_connections', False))

        if selection_changed and is_selecting_legacy_usb:
            if not self._show_legacy_usb_warning():
                self._restore_ipp_over_usb_selection(model)
                return

        if selection_changed:
            self._cached_driverless_ppd = None
            self._cached_driverless_ppd_name = None
            device._driverless_failed = False
            self._initialiseAutoVariables()
            self.id_matched_ppdnames = []
            self.ppd = None
        self.device = device
        self.lblNPDeviceDescription.set_text ('')
        page = self.new_printer_device_tabs.get (device.type, self.PAGE_SELECT_DEVICE)
        self.ntbkNPType.set_current_page(page)

        debugprint("Selected connection type. URI: %s" % device.uri)
        location = ''
        type = device.type
        url = device.uri.split(":", 1)[-1]
        if page == self.PAGE_DESCRIBE_PRINTER:
            # This is the "no options" page, with just a label to describe
            # the selected device.
            if device.type == "parallel":
                text = _("A printer connected to the parallel port.")
            elif device.type == "usb":
                if (hasattr(device, "uri") and
                    device.uri.lower().find("fax") > -1):
                    device.menuentry = _("Fax") + " - " + _("USB")
                    text = _("A fax machine or the fax function "
                             "of a multi-function device connected "
                             "to a USB port.")
                else:
                    text = _("A printer connected to a USB port.")
            elif device.type == "bluetooth":
                text = _("A printer connected via Bluetooth.")
            elif device.type == "hp":
                text = _("HPLIP software driving a printer, "
                         "or the printer function of a multi-function device.")
            elif device.type == "hpfax":
                text = _("HPLIP software driving a fax machine, "
                         "or the fax function of a multi-function device.")
            elif device.type == "hal":
                text = _("Local printer detected by the "
                         "Hardware Abstraction Layer (HAL).")
            elif device.type == "dnssd" or device.type == "mdns":
                (scheme, rest) = urllib.parse.splittype (device.uri)
                (name, rest) = urllib.parse.splithost (rest)
                (cupsqueue, rest) = urllib.parse.splitquery (rest)
                if cupsqueue != '' and cupsqueue[0] == '/':
                    cupsqueue = cupsqueue[1:]
                if cupsqueue == 'cups':
                    text = _("Remote CUPS printer via DNS-SD")
                else:
                    text = _("Network printer via DNS-SD")
            else:
                text = urllib.parse.unquote (device.uri)

            self.lblNPDeviceDescription.set_text (text)
        elif device.type=="socket":
            (scheme, rest) = urllib.parse.splittype (device.uri)
            host = ''
            port = 9100
            if scheme == "socket":
                (hostport, rest) = urllib.parse.splithost (rest)
                (host, port) = urllib.parse.splitnport (hostport, defport=port)
                debugprint ("socket: host is %s, port is %s" % (host,
                                                                repr (port)))
                if device.location != '':
                    location = device.location
                else:
                    location = host
            self.entNPTJetDirectHostname.set_text (host)
            self.entNPTJetDirectPort.set_text (str (port))
        elif device.type=="serial":
            if not device.is_class:
                parts = device.uri.split("?", 1)
                if len (parts) > 1:
                    options = parts[1]
                else:
                    options = ""

                options = options.split("+")
                option_dict = {}
                for option in options:
                    name, value = option.split("=")
                    option_dict[name] = value

                for widget, name in (
                    (self.cmbNPTSerialBaud, "baud"),
                    (self.cmbNPTSerialBits, "bits"),
                    (self.cmbNPTSerialParity, "parity"),
                    (self.cmbNPTSerialFlow, "flow")):
                    if name in option_dict: # option given in URI?
                        model = widget.get_model()
                        iter = model.get_iter_first()
                        nr = 0
                        while iter:
                            value = model.get(iter,1)[0]
                            if str (value) == str (option_dict[name]):
                                break
                            iter = model.iter_next(iter)
                            nr += 1

                        if iter:
                            widget.set_active(nr)
                        else:
                            widget.set_active (0)
                    else:
                        widget.set_active(0)

        # XXX FILL TABS FOR VALID DEVICE URIs
        elif device.type=="lpd":
            self.entNPTLpdHost.set_text ('')
            self.entNPTLpdQueue.set_text ('')
            self.entNPTLpdQueue.set_completion (None)
            self.btnNPTLpdProbe.set_sensitive (False)
            if len (device.uri) > 6:
                host = device.uri[6:]
                i = host.find ("/")
                if i != -1:
                    printer = host[i + 1:]
                    host = host[:i]
                else:
                    printer = ""
                self.entNPTLpdHost.set_text (host)
                self.entNPTLpdQueue.set_text (printer)
                location = host
                self.btnNPTLpdProbe.set_sensitive (True)
        elif device.uri == "smb":
            self.entSMBURI.set_text('')
            self.btnSMBVerify.set_sensitive(False)
        elif device.type == "smb":
            self.entSMBUsername.set_text ('')
            self.entSMBPassword.set_text ('')
            self.entSMBURI.set_text(device.uri[6:])
            self.set_btnSMBVerify_sensitivity (True)
        else:
            if device.uri:
                self.entNPTDevice.set_text(device.uri)

        try:
            if len (location) == 0 and self.device.device_class == "direct":
                # Set location to the name of this host.
                if (self._host == 'localhost' or
                    self._host[0] == '/'):
                    u = os.uname ()
                    location = u[1]
                else:
                    location = self._host

            # Pre-fill location field.
            self.entNPLocation.set_text (location)
        except:
            nonfatalException ()

        self.setNPButtons()

    def on_entNPTLpdHost_changed(self, ent):
        hostname = ent.get_text()
        self.btnNPTLpdProbe.set_sensitive (len (hostname) > 0)
        self.setNPButtons()

    def on_entNPTLpdQueue_changed(self, ent):
        self.setNPButtons()

    def on_btnNPTLpdProbe_clicked(self, button):
        # read hostname, probe, fill printer names
        hostname = self.entNPTLpdHost.get_text()
        server = probe_printer.LpdServer(hostname)

        self.lblWait.set_markup ('<span weight="bold" size="larger">' +
                                 _('Searching') + '</span>\n\n' +
                                 _('Searching for printers'))
        self.WaitWindow.set_transient_for (self.NewPrinterWindow)
        self.WaitWindow.show_now ()
        busy (self.WaitWindow)
        def stop (widget, event):
            server.destroy ()
            return True

        self.WaitWindow.disconnect (self.WaitWindow_handler)
        signal = self.WaitWindow.connect ("delete-event", stop)
        printers = server.probe()
        self.WaitWindow.disconnect (signal)
        self.WaitWindow_handler = self.WaitWindow.connect ("delete-event",
                                                           on_delete_just_hide)
        self.WaitWindow.hide ()

        model = Gtk.ListStore (str)
        for printer in printers:
            model.append ([printer])

        completion = Gtk.EntryCompletion ()
        completion.set_model (model)
        completion.set_text_column (0)
        completion.set_minimum_key_length (0)
        self.entNPTLpdQueue.set_completion (completion)

    ### Find Network Printer
    def on_entNPTNetworkHostname_changed(self, ent):
        text = ent.get_text ()
        if text.find (":") != -1:
            # The user is typing in a URI.  In that case, switch to URI entry.
            ent.set_text ('')
            debugprint ("URI detected (%s) -> Enter URI" % text)
            self.entNPTDevice.set_text (text)
            model = self.tvNPDevices.get_model ()
            path = model.get_path (self.devices_uri_iter)
            self.tvNPDevices.set_cursor (path=path,
                                         start_editing=False)
            self.entNPTDevice.select_region (0, 0)
            self.entNPTDevice.set_position (-1)
            return

        allowed_chars = string.ascii_letters+string.digits+'_-.:%[]'
        self.entry_changed(ent, allowed_chars)
        s = ent.get_text ()
        self.btnNetworkFind.set_sensitive (len (s) > 0)
        self.lblNetworkFindNotFound.hide ()
        self.setNPButtons ()

    def on_btnNetworkFind_clicked(self, button):
        host = self.entNPTNetworkHostname.get_text ()

        def found_callback (new_device):
            if self.printer_finder is None:
                return

            GLib.idle_add (self.found_network_printer_callback, new_device)

        self.btnNetworkFind.set_sensitive (False)
        self.entNPTNetworkHostname.set_sensitive (False)
        self.network_found = 0
        self.lblNetworkFindNotFound.hide ()
        self.lblNetworkFindSearching.show_all ()
        finder = probe_printer.PrinterFinder ()
        finder.find (host, found_callback)
        self.printer_finder = finder

    def found_network_printer_callback (self, new_device):
        if new_device:
            self.network_found += 1
            dev = PhysicalDevice (new_device)
            try:
                i = self.devices.index (dev)

                # Adding a new URI to an existing physical device.
                self.devices[i].add_device (new_device)

                (path, column) = self.tvNPDevices.get_cursor ()
                if path:
                    model = self.tvNPDevices.get_model ()
                    iter = model.get_iter (path)
                    if model.get_value (iter, 1) == self.devices[i]:
                        self.on_tvNPDevices_cursor_changed (self.tvNPDevices)
            except ValueError:
                # New physical device.
                dev.checked_hplip = True
                self.devices.append (dev)
                self.devices.sort ()
                model = self.tvNPDevices.get_model ()

                # Classify and insert under the appropriate category
                classification = _classify_network_device(new_device, dev)
                if classification == 'DNS_SD':
                    parent_iter = self.devices_dnssd_iter
                else:
                    parent_iter = self.devices_legacy_iter

                iter = model.append (parent_iter, row=[dev.get_info (), dev, False])

                # If this is the first one we've found, select it.
                if self.network_found == 1:
                    path = model.get_path (iter)
                    self.tvNPDevices.set_cursor (path, None, False)
        else:
            self.printer_finder = None
            self.lblNetworkFindSearching.hide ()
            self.entNPTNetworkHostname.set_sensitive (True)
            self.btnNetworkFind.set_sensitive (True)
            if self.network_found == 0:
                self.lblNetworkFindNotFound.set_markup ('<i>' +
                                                        _("No printer was "
                                                          "found at that "
                                                          "address.") + '</i>')
                self.lblNetworkFindNotFound.show ()

    ###

    def getDeviceURI(self):
        if self.dialog_mode in ['printer_with_uri', 'ppd'] or (
                self.dialog_mode == "duplicate" and
                getattr(self, 'duplicate_driver_selection', False)):
            return self.device.uri

        type = self.device.type
        page = self.new_printer_device_tabs.get (type, self.PAGE_SELECT_DEVICE)
        device = type
        if page == self.PAGE_DESCRIBE_PRINTER:
            # The "no options page".  We already have the URI.
            device = self.device.uri
        elif type == "socket": # JetDirect
            host = self.entNPTJetDirectHostname.get_text()
            port = self.entNPTJetDirectPort.get_text()
            if host:
                device += "://" + host
                if port:
                    device += ":" + port
        elif type == "lpd": # LPD
            host = self.entNPTLpdHost.get_text()
            printer = self.entNPTLpdQueue.get_text()
            if host:
                device += "://" + host
                if printer:
                    device += "/" + printer
        elif type == "serial": # Serial
            options = []
            for widget, name in (
                (self.cmbNPTSerialBaud, "baud"),
                (self.cmbNPTSerialBits, "bits"),
                (self.cmbNPTSerialParity, "parity"),
                (self.cmbNPTSerialFlow, "flow")):
                model = widget.get_model ()
                iter = widget.get_active_iter()
                option = model.get_value (iter, 1)
                if option != "":
                    options.append(name + "=" + option)
            options = "+".join(options)
            device =  self.device.uri.split("?")[0] #"serial:/dev/ttyS%s"
            if options:
                device = device + "?" + options
        elif type == "smb":
            uri = self.entSMBURI.get_text ()
            (group, host, share, u, p) = SMBURI (uri=uri).separate ()
            user = ''
            password = ''
            if self.rbtnSMBAuthSet.get_active ():
                user = self.entSMBUsername.get_text ()
                password = self.entSMBPassword.get_text ()
            uri = SMBURI (group=group, host=host, share=share,
                          user=user, password=password).get_uri ()
            if uri:
                device += "://" + uri
        else:
            device = self.entNPTDevice.get_text()
        return device

    # PPD

    def on_rbtnNPFoomatic_toggled(self, widget):
        rbtn1 = self.rbtnNPFoomatic.get_active()
        rbtn2 = self.rbtnNPPPD.get_active()
        rbtn3 = self.rbtnNPDownloadableDriverSearch.get_active()
        self.tvNPMakes.set_sensitive(rbtn1)
        self.filechooserPPD.set_sensitive(rbtn2)

        if rbtn1:
            page = self.PAGE_DESCRIBE_PRINTER
        if rbtn2:
            page = self.PAGE_SELECT_DEVICE
        if rbtn3:
            page = self.PAGE_SELECT_INSTALL_METHOD
        self.ntbkPPDSource.set_current_page (page)

        if not rbtn3 and self.opreq:
            # Need to cancel a search in progress.
            for handler in self.opreq_handlers:
                self.opreq.disconnect (handler)

            self.opreq_handlers = None
            self.opreq.cancel ()
            self.opreq = None

            self.btnNPDownloadableDriverSearch.set_sensitive (True)
            self.btnNPDownloadableDriverSearch_label.set_text (_("Search"))
            # Clear printer list.
            model = Gtk.ListStore (str, str)
            combobox = self.cmbNPDownloadableDriverFoundPrinters
            combobox.set_model (model)
            combobox.set_sensitive (False)

        for widget in [self.entNPDownloadableDriverSearch,
                       self.cmbNPDownloadableDriverFoundPrinters]:
            widget.set_sensitive(rbtn3)
        self.btnNPDownloadableDriverSearch.\
            set_sensitive (rbtn3 and (self.opreq is None))

        self.setNPButtons()

    def on_filechooserPPD_selection_changed(self, widget):
        self.setNPButtons()

    def on_btnNPDownloadableDriverSearch_clicked(self, widget):
        self.searchedfordriverpackages = True
        if self.opreq is not None:
            for handler in self.opreq_handlers:
                self.opreq.disconnect (handler)

            self.opreq_handlers = None
            self.opreq.cancel ()
            self.opreq = None

        widget.set_sensitive (False)
        label = self.btnNPDownloadableDriverSearch_label
        label.set_text (_("Searching"))
        searchterm = self.entNPDownloadableDriverSearch.get_text ()
        debugprint ('Searching for "%s"' % repr (searchterm))
        self.opreq = OpenPrintingRequest ()
        self.opreq_handlers = []
        self.opreq_handlers.append (
            self.opreq.connect ('finished',
                                self.opreq_user_search_done))
        self.opreq_handlers.append (
            self.opreq.connect ('error',
                                self.opreq_user_search_error))
        self.opreq.searchPrinters (searchterm)
        self.cmbNPDownloadableDriverFoundPrinters.set_sensitive (False)

    def opreq_user_search_done (self, opreq, printers, drivers):
        for handler in self.opreq_handlers:
            opreq.disconnect (handler)

        self.opreq_user_search = True
        self.opreq_handlers = None
        self.opreq = None

        self.founddownloadabledrivers = True
        self.downloadable_printers = printers
        self.downloadable_drivers = drivers

        button = self.btnNPDownloadableDriverSearch
        label = self.btnNPDownloadableDriverSearch_label
        try:
            label.set_text (_("Search"))
            button.set_sensitive (True)
            model = Gtk.ListStore (str, str)
            if len (self.downloadable_printers) != 1:
                if len (self.downloadable_printers) > 1:
                    first = _("-- Select from search results --")
                else:
                    first = _("-- No matches found --")

                iter = model.append (None)
                model.set_value (iter, 0, first)
                model.set_value (iter, 1, '')

            sorted_list = []
            for printer_id, printer_name in self.downloadable_printers:
                sorted_list.append ((printer_id, printer_name))

            sorted_list.sort (key=functools.cmp_to_key(lambda x, y: cups.modelSort (x[1], y[1])))
            sought = self.entNPDownloadableDriverSearch.get_text ().lower ()
            select_index = 0
            for id, name in sorted_list:
                iter = model.append (None)
                model.set_value (iter, 0, name)
                model.set_value (iter, 1, id)
                if name.lower () == sought:
                    select_index = model.get_path (iter)[0]
            combobox = self.cmbNPDownloadableDriverFoundPrinters
            combobox.set_model (model)
            combobox.set_active (select_index)
            combobox.set_sensitive (True)
            self.setNPButtons ()
        except:
            nonfatalException()

    def opreq_user_search_error (self, opreq, status, err):
        debugprint ("OpenPrinting request failed (%d): %s" % (status,
                                                              repr (err)))
        self.opreq_user_search_done (opreq, list(), dict())

    def on_cmbNPDownloadableDriverFoundPrinters_changed(self, widget):
        self.setNPButtons ()

        if self.opreq is not None:
            for handler in self.opreq_handlers:
                self.opreq.disconnect (handler)

            self.opreq_handlers = None
            self.opreq.cancel ()
            self.opreq = None
            self.btnNPDownloadableDriverSearch.set_sensitive (True)
            self.btnNPDownloadableDriverSearch_label.set_text (_("Search"))

    def fillDownloadableDrivers(self):
        print ("filldownloadableDrivers")
        self.downloadable_driver_for_printer = None
        if self.opreq_user_search == True:
            widget = self.cmbNPDownloadableDriverFoundPrinters
            model = widget.get_model ()
            iter = widget.get_active_iter ()
            if iter:
                printer_id = model.get_value (iter, 1)
                printer_str = model.get_value (iter, 0)
                if printer_id == '':
                    widget.set_active (1)
                    iter = widget.get_active_iter ()
                    if iter:
                        printer_id = model.get_value (iter, 1)
                        printer_str = model.get_value (iter, 0)
                    else:
                        printer_id = None
                        printer_str = None
            else:
                printer_id = None
                printer_str = None
        else:
            printer_id, printer_str = self.downloadable_printers[0]

        if printer_id is None:
            # If none selected, show all.
            # This also happens for ID-matching.
            printer_ids = [x[0] for x in self.downloadable_printers]
        else:
            printer_ids = [printer_id]

        if printer_str:
            self.downloadable_driver_for_printer = printer_str

        model = Gtk.ListStore (str,                     # driver name
                               GObject.TYPE_PYOBJECT)   # driver data
        recommended_iter = None
        first_iter = None
        for printer_id in printer_ids:
            drivers = self.downloadable_drivers[printer_id]
            for driver in drivers.values ():
                if ((not 'ppds' in driver or
                     len(driver['ppds']) <= 0) and
                    (config.DOWNLOADABLE_ONLYPPD or
                     (not self._getDriverInstallationInfo (driver)))):
                    debugprint ("Removed invalid driver entry %s" % \
                                driver['name'])
                    continue
                iter = model.append (None)
                if first_iter is None:
                    first_iter = iter

                model.set_value (iter, 0, driver['name'])
                model.set_value (iter, 1, driver)

                if driver['recommended']:
                    recommended_iter = iter

        if first_iter is None:
            return False

        if not self.rbtnNPDownloadableDriverSearch.get_active() and \
           self.dialog_mode != "download_driver":
            iter = model.append (None)
            model.set_value (iter, 0, _("Local Driver"))
            model.set_value (iter, 1, 0)

        if recommended_iter is None:
            recommended_iter = first_iter

        treeview = self.tvNPDownloadableDrivers
        treeview.set_model (model)
        if recommended_iter is not None:
            treeview.get_selection ().select_iter (recommended_iter)
        self.on_tvNPDownloadableDrivers_cursor_changed(treeview)
        return True

    def on_rbtnNPDownloadLicense_toggled(self, widget):
        self.setNPButtons ()

    # PPD from foomatic

    def fillMakeList(self):
        self.recommended_make_selected = False
        makes = self.ppds.getMakes()
        debugprint("fillMakeList: makes=%s, auto_make=%s" % (makes, self.auto_make))
        model = self.tvNPMakes.get_model()
        model.clear()
        found = False
        if self.auto_make:
            auto_make_norm = cupshelpers.ppds.normalize (self.auto_make)
        else:
            auto_make_norm = None

        # Find make with the longest prefix matching device-make-and-model
        target_make = None
        max_prefix_len = 0
        make_and_model = getattr(self.device, 'make_and_model', None) if self.device is not None else None
        if not make_and_model and getattr(self, 'orig_ppd', None):
            for attr_name in ("ModelName", "ShortNickName", "NickName"):
                attr = self.orig_ppd.findAttr(attr_name)
                if attr and attr.value:
                    make_and_model = attr.value
                    break

        if make_and_model:
            mm_lower = make_and_model.strip().lower()
            for make in makes:
                make_clean = make.strip()
                make_lower = make_clean.lower()
                if make_lower and mm_lower.startswith(make_lower) and len(make_lower) > max_prefix_len:
                    target_make = make
                    max_prefix_len = len(make_lower)

        # Fallback to orig_ppd Manufacturer if no prefix matched
        if target_make is None and getattr(self, 'orig_ppd', None):
            attr = self.orig_ppd.findAttr("Manufacturer")
            if attr and attr.value:
                mfg_norm = cupshelpers.ppds.normalize(attr.value)
                if mfg_norm and mfg_norm not in ("", "generic", "unknown"):
                    for make in makes:
                        if cupshelpers.ppds.normalize(make) == mfg_norm:
                            target_make = make
                            break

        # Fallback to recommended auto_make if no prefix matched
        if target_make is None and auto_make_norm and auto_make_norm not in ("", "generic", "unknown"):
            for make in makes:
                if cupshelpers.ppds.normalize(make) == auto_make_norm:
                    target_make = make
                    break

        for make in makes:
            make_norm = cupshelpers.ppds.normalize (make)
            recommended = (auto_make_norm and
                           make_norm == auto_make_norm)
            if self.device and self.device.make_and_model and recommended:
                if getattr(self, 'auto_driver', None) and self.auto_driver.startswith("driverless:"):
                    clean_name = self.device.make_and_model
                    mfg = self.device.id_dict.get("MFG", "")
                    mdl = self.device.id_dict.get("MDL", "")
                    if mfg and mdl:
                        if mdl.lower().startswith(mfg.lower()) or mdl.lower().replace("(r)","").startswith(mfg.lower()):
                            clean_name = mdl
                        elif clean_name.lower().startswith(mfg.lower() + " " + mfg.lower()):
                            clean_name = clean_name[len(mfg)+1:]
                    text = clean_name + _(" (driverless, recommended)")
                else:
                    text = make + _(" (recommended)")
            else:
                text = make

            iter = model.append((text, make,))

            if target_make is not None and make == target_make and not found:
                path = model.get_path(iter)
                self.tvNPMakes.set_cursor (path, None, False)
                self.tvNPMakes.scroll_to_cell(path, None,
                                              True, 0.5, 0.5)
                found = True

        if not found:
            self.tvNPMakes.set_cursor (Gtk.TreePath(), None, False)
            self.tvNPMakes.scroll_to_cell(0, None, True, 0.0, 0.0)

        debugprint("fillMakeList: target_make=%s, cursor_found=%s" % (target_make, found))

        # Also pre-fill the OpenPrinting.org search box.
        search = ''
        if self.device and self.device.id_dict:
            devid_dict = self.device.id_dict
            if devid_dict["MFG"] and devid_dict["MDL"]:
                search = devid_dict["MFG"] + " " + devid_dict["MDL"]
            elif devid_dict["DES"]:
                search = devid_dict["DES"]
            elif devid_dict["MFG"]:
                search = devid_dict["MFG"]
        if search == '' and self.auto_make is not None:
            search += self.auto_make
            if self.auto_model is not None:
                search += " " + self.auto_model
        if (search.startswith("Generic") or
            search.startswith("Unknown")):
            search = ''
        self.entNPDownloadableDriverSearch.set_text (search)

    def on_tvNPMakes_cursor_changed(self, tvNPMakes):
        path, column = tvNPMakes.get_cursor()
        if path is not None and self.ppds is not None:
            model = tvNPMakes.get_model ()
            iter = model.get_iter (path)
            self.NPMake = model.get(iter, 1)[0]
            recommended_make = (self.auto_make and
                                cupshelpers.ppds.normalize (self.auto_make) ==
                                cupshelpers.ppds.normalize (self.NPMake))
            self.recommended_make_selected = recommended_make
            self.fillModelList()

    def models_visible_func(self, model, iter, data):
        """Filter function for models list."""
        search_text = self.entryNPModelsSearch.get_text().lower()
        if not search_text:
            return True
        # Check both the display text (column 0) and the actual model name (column 1)
        display_text = model.get(iter, 0)[0].lower()
        model_name = model.get(iter, 1)[0].lower()
        return search_text in display_text or search_text in model_name

    def on_entryNPModelsSearch_changed(self, entry):
        """Handle search text changes."""
        if self.models_filter:
            self.models_filter.refilter()

    def fillModelList(self):
        self.recommended_model_selected = False
        self.entryNPModelsSearch.set_text("")  # Clear filter when make changes
        models = self.ppds.getModels(self.NPMake)
        # Clear the underlying liststore, not the filter model
        self.models_liststore.clear()
        selected = False
        is_auto_make = (cupshelpers.ppds.normalize (self.NPMake) ==
                        cupshelpers.ppds.normalize (self.auto_make))
        if is_auto_make:
            auto_model_norm = cupshelpers.ppds.normalize (self.auto_model)

        for pmodel in models:
            recommended = (is_auto_make and
                           cupshelpers.ppds.normalize (pmodel) ==
                           auto_model_norm)
            if self.device and self.device.make_and_model and recommended:
                text = pmodel + _(" (recommended)")
            else:
                text = pmodel

            iter = self.models_liststore.append((text, pmodel,))
            if recommended:
                # Get the path in the filter model, not the liststore
                child_path = self.models_liststore.get_path(iter)
                filter_path = self.models_filter.convert_child_path_to_path(child_path)
                if filter_path is not None:
                    self.tvNPModels.set_cursor (filter_path, None, False)
                    self.tvNPModels.scroll_to_cell(filter_path, None,
                                                   True, 0.5, 0.5)
                selected = True
        if not selected:
            self.tvNPModels.set_cursor (Gtk.TreePath(), None, False)
            self.tvNPModels.scroll_to_cell(0, None, True, 0.0, 0.0)
        self.tvNPModels.columns_autosize()

    def fillDriverList(self, pmake, pmodel):
        self.NPModel = pmodel
        model = self.tvNPDrivers.get_model()
        model.clear()

        if self.device:
            devid = self.device.id_dict
        else:
            devid = None

        if (self.device and self.device.make_and_model and
            self.recommended_model_selected and
            self.id_matched_ppdnames):
            # Use the actual device-make-and-model string.
            make_and_model = self.device.make_and_model

            # and the ID-matched list of PPDs.
            self.NPDrivers = self.id_matched_ppdnames
            debugprint ("ID matched PPDs: %s" % repr (self.NPDrivers))
        elif self.ppds:
            # Use a generic make and model string for generating the
            # driver preference list.
            make_and_model = pmake + " " + pmodel
            ppds = self.ppds.getInfoFromModel(pmake, pmodel)
            ppdnames = list(ppds.keys ())

            files = self.installed_driver_files
            try:
                self.NPDrivers = self.ppds.orderPPDNamesByPreference(ppdnames,
                                                                     files,
                                                                     make_and_model,
                                                                     devid)
            except:
                nonfatalException ()
                self.NPDrivers = ppdnames

            # Put the current driver first.
            if self.auto_driver and self.device:
                drivers = []
                for driver in self.NPDrivers:
                    if driver == self.auto_driver:
                        drivers.insert (0, driver)
                    else:
                        drivers.append (driver)

                self.NPDrivers = drivers
        else:
            # No available PPDs for some reason(!)
            debugprint ("No PPDs available?")
            self.NPDrivers = []

        if getattr(self.device, '_driverless_failed', False):
            self.NPDrivers = [
                p for p in self.NPDrivers
                if not p.startswith("driverless:")
            ]

        driverlist = []
        NPDrivers = []
        i = 0
        for ppdname in self.NPDrivers:
            ppd = self.ppds.getInfoFromPPDName (ppdname)
            driver = _singleton (ppd["ppd-make-and-model"])
            driver = driver.replace(" (recommended)", "")
            is_driverless = (isinstance(ppdname, str) and
                             ppdname.startswith("driverless:") and
                             not ppdname.startswith("driverless-fax:"))

            if not is_driverless:
                try:
                    lpostfix = " [%s]" % _singleton (ppd["ppd-natural-language"])
                    driver += lpostfix
                except KeyError:
                    pass

            duplicate = (driver, is_driverless) in driverlist

            if (not (self.device and self.device.make_and_model) and
                self.auto_driver == ppdname):
                driverlist.append ((driver, is_driverless))
                NPDrivers.append (ppdname)
                i += 1
                suffix = _(" (driverless, Current)") if is_driverless else _(" (Current)")
                iter = model.append ((driver + suffix,))
                path = model.get_path (iter)
                self.tvNPDrivers.get_selection().select_path(path)
                self.tvNPDrivers.scroll_to_cell(path, None, True, 0.5, 0.0)
            elif self.device and i == 0:
                driverlist.append ((driver, is_driverless))
                NPDrivers.append (ppdname)
                i += 1
                suffix = _(" (driverless, recommended)") if is_driverless else _(" (recommended)")
                iter = model.append ((driver + suffix,))
                path = model.get_path (iter)
                self.tvNPDrivers.get_selection().select_path(path)
                self.tvNPDrivers.scroll_to_cell(path, None, True, 0.5, 0.0)
            else:
                if duplicate:
                    continue
                driverlist.append ((driver, is_driverless))
                NPDrivers.append (ppdname)
                i += 1
                suffix = _(" (driverless)") if is_driverless else ""
                model.append((driver + suffix, ))

        self.NPDrivers = NPDrivers
        self.tvNPDrivers.columns_autosize()

    def on_NPDrivers_query_tooltip(self, tv, x, y, keyboard_mode, tooltip):
        if keyboard_mode:
            path = tv.get_cursor()[0]
            if path is None:
                return False
        else:
            bin_x, bin_y = tv.convert_widget_to_bin_window_coords(x, y)
            ret = tv.get_path_at_pos (bin_x, bin_y)
            if ret is None:
                return False
            path = ret[0]

        drivername = self.NPDrivers[path[0]]
        ppddict = self.ppds.getInfoFromPPDName(drivername)
        markup = _singleton (ppddict['ppd-make-and-model'])
        if (drivername.startswith ("foomatic:")):
            markup += " "
            markup += _("This PPD is generated by foomatic.")
        tooltip.set_markup(markup)
        return True

    def on_tvNPModels_cursor_changed(self, widget):
        path, column = widget.get_cursor()
        if path is not None:
            model = widget.get_model ()
            iter = model.get_iter (path)
            pmodel = model.get(iter, 1)[0]

            # Find out if this is the auto-detected make and model
            recommended_model = (self.recommended_make_selected and
                                 self.auto_model and
                                 self.auto_model.lower () == pmodel.lower ())
            self.recommended_model_selected = recommended_model
            self.fillDriverList(self.NPMake, pmodel)
            self.on_tvNPDrivers_cursor_changed(self.tvNPDrivers)

    def on_tvNPDrivers_cursor_changed(self, widget):
        self.setNPButtons()

    def on_tvNPDownloadableDrivers_cursor_changed(self, widget):
        # Clear out the properties.
        self.lblNPDownloadableDriverSupplier.set_text ('')
        self.lblNPDownloadableDriverLicense.set_text ('')
        self.lblNPDownloadableDriverDescription.set_text ('')
        self.lblNPDownloadableDriverSupportContacts.set_text ('')
        self.rbtnNPDownloadLicenseNo.set_active (True)
        self.frmNPDownloadableDriverLicenseTerms.hide ()

        selection = widget.get_selection ()
        if selection is None:
            return

        model, iter = selection.get_selected ()
        if not iter:
            path, column = widget.get_cursor()
            if iter:
                iter = model.get_iter (path)
            else:
                return
        driver = model.get_value (iter, 1)
        if driver == 0:
            self.ntbkNPDownloadableDriverProperties.set_current_page (self.PAGE_DESCRIBE_PRINTER)
            self.setNPButtons()
            return
        self.ntbkNPDownloadableDriverProperties.set_current_page (self.PAGE_SELECT_DEVICE)
        supplier = driver.get('supplier', _("OpenPrinting"))
        vendor = self.cbNPDownloadableDriverSupplierVendor
        active = driver['manufacturersupplied']

        def set_protect_active (widget, active):
            widget.protect_active = active
            widget.set_active (active)

        set_protect_active (vendor, active)
        self.lblNPDownloadableDriverSupplier.set_text (supplier)

        license = driver.get('license', _("Distributable"))
        patents = self.cbNPDownloadableDriverLicensePatents
        free = self.cbNPDownloadableDriverLicenseFree
        set_protect_active (patents, driver['patents'])
        set_protect_active (free, driver['freesoftware'])
        self.lblNPDownloadableDriverLicense.set_text (license)

        description = driver.get('shortdescription', _("None"))
        self.lblNPDownloadableDriverDescription.set_markup (description)

        if 'functionality' in driver:
            functionality = driver['functionality']
            for field in ["Graphics", "LineArt", "Photo", "Text"]:
                key = field.lower ()
                value = None
                hs = self.__dict__.get ("hsDownloadableDriverPerf%s" % field)
                unknown = self.__dict__.get ("lblDownloadableDriverPerf%sUnknown"
                                             % field)
                if key in functionality:
                    if hs:
                        try:
                            value = int (functionality[key])
                            hs.set_range (0, 100)
                            hs.set_value (value)
                            hs.show_all ()
                            unknown.hide ()
                        except:
                            pass

                if value is None:
                    hs.hide ()
                    unknown.show_all ()

        supportcontacts = ""
        if 'supportcontacts' in driver:
            for supportentry in driver['supportcontacts']:
                if supportentry['name']:
                    supportcontact = " - " + supportentry['name']
                    supportcontact_extra = ""
                    if supportentry['url']:
                        supportcontact_extra = supportcontact_extra + \
                            supportentry['url']
                    if supportentry['level']:
                        if supportcontact_extra:
                            supportcontact_extra = supportcontact_extra + _(", ")
                        supportcontact_extra = supportcontact_extra + \
                            supportentry['level']
                    if supportcontact_extra:
                        supportcontact = supportcontact + \
                            _("\n(%s)") % supportcontact_extra
                        if supportcontacts:
                            supportcontacts = supportcontacts + "\n"
                        supportcontacts = supportcontacts + supportcontact
        if not supportcontacts:
            supportcontacts = _("No support contacts known")
        self.lblNPDownloadableDriverSupportContacts.set_text (supportcontacts)
        if 'licensetext' in driver:
            self.frmNPDownloadableDriverLicenseTerms.show ()
            terms = driver.get('licensetext', _("Not specified."))
            self.tvNPDownloadableDriverLicense.get_buffer ().set_text (terms)
        else:
            self.frmNPDownloadableDriverLicenseTerms.hide ()
        if not driver['nonfreesoftware'] and not driver['patents']:
            self.rbtnNPDownloadLicenseYes.set_active (True)
            self.rbtnNPDownloadLicenseYes.hide ()
            self.rbtnNPDownloadLicenseNo.hide ()
        else:
            self.rbtnNPDownloadLicenseNo.set_active (True)
            self.rbtnNPDownloadLicenseYes.show ()
            self.rbtnNPDownloadLicenseNo.show ()
            self.frmNPDownloadableDriverLicenseTerms.show ()
            terms = driver.get('licensetext', _("Not specified."))
            self.tvNPDownloadableDriverLicense.get_buffer ().set_text (terms)

        if 'ppds' in driver and len(driver["ppds"]) > 0:
            self.founddownloadableppd = True
        else:
            self.founddownloadableppd = False

        self.setNPButtons()

    def getNPPPD(self):
        cached = getattr(self, '_cached_driverless_ppd', None)

        ppd = None
        _driverless_attempt = False
        if getattr(self.device, 'driverless', False):
            if cached is not None:
                self._cached_driverless_ppd = None
                return cached
            ppd = self.auto_driver
            _driverless_attempt = True
        else:
            try:
                if ((self.rbtnNPFoomatic.get_active() or
                        len(self.installed_driver_files) > 0) and
                    self.founddownloadableppd == False):
                    model, iter = self.tvNPDrivers.get_selection().get_selected()
                    nr = model.get_path(iter)[0]
                    ppd = self.NPDrivers[nr]
                elif self.rbtnNPPPD.get_active():
                    ppd = cups.PPD(self.filechooserPPD.get_filename())
                else:
                    # PPD of the driver downloaded from OpenPrinting XXX
                    treeview = self.tvNPDownloadableDrivers
                    model, iter = treeview.get_selection ().get_selected ()
                    driver = model.get_value (iter, 1)
                    if driver != 0 and 'ppds' in driver:
                        # Only need to download a PPD.
                        if (len(driver['ppds']) > 0):
                            file_to_download = driver['ppds'][0]
                            debugprint ("ppd file to download [" + file_to_download+ "]")
                            file_to_download = file_to_download.strip()
                            if (len(file_to_download) > 0):
                                ppdurlobj = urllib.request.urlopen(file_to_download)
                                ppdcontent = ppdurlobj.read()
                                ppdurlobj.close()
                                with tempfile.NamedTemporaryFile () as tmpf:
                                    tmpf.write(ppdcontent)
                                    tmpf.flush ()
                                    ppd = cups.PPD(tmpf.name)

            except (RuntimeError, urllib.error.HTTPError) as e:
                debugprint ("RuntimeError: " + repr (e))
                if self.rbtnNPFoomatic.get_active():
                    # Foomatic database problem of some sort.
                    err_title = _('Database error')
                    err_text = _("The '%s' driver cannot be "
                                 "used with printer '%s %s'.")
                    model, iter = (self.tvNPDrivers.get_selection().
                                   get_selected())
                    nr = model.get_path(iter)[0]
                    driver = self.NPDrivers[nr]
                    if driver.startswith ("gutenprint"):
                        # This printer references some XML that is not
                        # installed by default.  Point the user at the
                        # package they need to install.
                        err = _("You will need to install the '%s' package "
                                "in order to use this driver.") % \
                                "gutenprint-foomatic"
                    else:
                        err = err_text % (driver, self.NPMake, self.NPModel)
                elif self.rbtnNPPPD.get_active():
                    # This error came from trying to open the PPD file.
                    err_title = _('PPD error')
                    filename = self.filechooserPPD.get_filename()
                    err = _('Failed to read PPD file.  Possible reason '
                            'follows:') + '\n'
                    try:
                        # We want this to be in the current natural language,
                        # so we intentionally don't set LC_ALL=C here.
                        p = subprocess.Popen (['/usr/bin/cupstestppd',
                                               '-rvv', filename],
                                              close_fds=True,
                                              stdin=subprocess.DEVNULL,
                                              stdout=subprocess.PIPE,
                                              stderr=subprocess.PIPE)
                        (stdout, stderr) = p.communicate ()
                        err += stdout.decode ()
                    except:
                        # Problem executing command.
                        raise
                else:
                    # Failed to get PPD downloaded from OpenPrinting XXX
                    err_title = _('Downloadable drivers')
                    err = _("Failed to download PPD.")

                show_error_dialog (err_title, err, self.NewPrinterWindow)
                return None

        if cached is not None and isinstance(ppd, str) and ppd.startswith("driverless:"):
            self._cached_driverless_ppd = None
            return cached

        debugprint("ppd: " + repr(ppd))

        if isinstance(ppd, str):
            self.cups._begin_operation (_("fetching PPD"))
            try:
                if ppd != "raw":
                    if isinstance(getattr(self, 'cups', None), authconn.Connection):
                        f = self.cups.run_on_worker(self.cups.getServerPPD)(ppd)
                    else:
                        f = self.cups.getServerPPD(ppd)
                    ppd = cups.PPD(f)
                    os.unlink(f)
            except RuntimeError:
                nonfatalException()
                debugprint ("libcups from CUPS 1.3 not available: never mind")
                if _driverless_attempt:
                    ppd = None
            except cups.IPPError:
                nonfatalException()
                debugprint ("CUPS 1.3 server not available: never mind")
                if _driverless_attempt:
                    ppd = None

            self.cups._end_operation ()

        return ppd

    # Installable Options

    def fillNPInstallableOptions(self):
        debugprint ("Examining installable options")
        self.installable_options = False
        self.options = { }

        container = self.vbNPInstallOptions
        for child in container.get_children():
            container.remove(child)

        if not self.ppd:
            l = Gtk.Label(label=_("No Installable Options"))
            container.add(l)
            l.show()
            debugprint ("No PPD so no installable options")
            return

        # build option tabs
        for group in self.ppd.optionGroups:
            if group.name != "InstallableOptions":
                continue
            self.installable_options = True
            grid = Gtk.Grid()
            grid.set_column_spacing(6)
            grid.set_row_spacing(6)
            container.add(grid)
            rows = 0

            for nr, option in enumerate(group.options):
                if option.keyword == "PageRegion":
                    continue
                rows += 1
                o = OptionWidget(option, self.ppd, self)
                grid.attach(o.conflictIcon, 0, nr, 1, 1)

                hbox = Gtk.Box()
                if o.label:
                    a = Gtk.Alignment.new (0.5, 0.5, 1.0, 1.0)
                    a.set_padding (0, 0, 0, 6)
                    a.add (o.label)
                    grid.attach(a, 1, nr, 1, 1)
                    grid.attach(hbox, 2, nr, 1, 1)
                else:
                    grid.attach(hbox, 1, nr, 2, 1)
                hbox.pack_start(o.selector, False, False, 0)
                self.options[option.keyword] = o
        if not self.installable_options:
            l = Gtk.Label(label=_("No Installable Options"))
            container.add(l)
            l.show()
        self.scrNPInstallableOptions.hide()
        self.scrNPInstallableOptions.show_all()


    # Create new Printer
    def on_btnNPApply_clicked(self, widget):
        if self.fetchDevices_conn:
            self.fetchDevices_conn.destroy ()
            self.fetchDevices_conn = None

        if self.ppdsloader:
            self.ppdsloader.destroy ()
            self.ppdsloader = None
            self._hide_searching_spinner()

        if self.printer_finder:
            self.printer_finder.cancel ()
            self.printer_finder = None

        if self.dialog_mode in ("class", "printer", "printer_with_uri", "duplicate"):
            name = self.entNPName.get_text()
            location = self.entNPLocation.get_text()
            info = self.entNPDescription.get_text()
            isShared = self.isSharedCbx.get_active()
        else:
            name = self._name
            isShared = self.isShared

        ppd = self.ppd

        if self.dialog_mode == "class":
            self.btnNPApply.set_sensitive(False)
            if hasattr(self, 'btnNPCancel'):
                self.btnNPCancel.set_sensitive(False)
            members = getCurrentClassMembers(self.tvNCMembers)
            try:
                for member in members:
                    try:
                        self._run_blocking(self.cups.addPrinterToClass, member, name,
                                           spinner_text=_("Applying changes"))
                    except RuntimeError:
                        # Printer already in class?
                        continue
            except cups.IPPError as e:
                (e, msg) = e.args
                self.show_IPP_Error(e, msg)
                self.setNPButtons()
                return
            if getattr(self, '_cancelled', False) or getattr(self, '_op_abandoned', False):
                self._op_abandoned = False
                return
        elif self.dialog_mode == "printer" or \
                self.dialog_mode == "printer_with_uri" or \
                self.dialog_mode == "duplicate":
            uri = None
            if self.device.uri:
                uri = self.device.uri
            else:
                uri = self.getDeviceURI()
            if not self.ppd: # XXX needed?
                # Go back to previous page to re-select driver.
                self.nextNPTab(-1)
                return

            self._apply_ipp_usb_configuration()

            # write Installable Options to ppd
            for option in self.options.values():
                option.writeback()

            self.btnNPApply.set_sensitive(False)
            if hasattr(self, 'btnNPCancel'):
                self.btnNPCancel.set_sensitive(False)
            self.cups._begin_operation (_("adding printer %s") % name)
            try:
                if isinstance(ppd, str):
                    self._run_blocking(self.cups.addPrinter, name, ppdname=ppd,
                                       device=uri, info=info, location=location,
                                       spinner_text=_("Applying changes"))
                elif ppd is None: # raw queue
                    self._run_blocking(self.cups.addPrinter, name, device=uri,
                                       info=info, location=location,
                                       spinner_text=_("Applying changes"))
                else:
                    # Note: LC_MESSAGES is used here to determine the
                    # page size instead of LC_PAPER. This is not
                    # really correct, but it's what CUPS does so to
                    # avoid confusion we'll follow that method.
                    cupshelpers.setPPDPageSize(ppd, self.language[0])
                    self._run_blocking(self.cups.addPrinter, name, ppd=ppd, device=uri,
                                       info=info, location=location,
                                       spinner_text=_("Applying changes"))
            except cups.IPPError as e:
                (e, msg) = e.args
                self.show_IPP_Error(e, msg)
                self.cups._end_operation()
                self.setNPButtons()
                return
            except:
                self.cups._end_operation()
                self.setNPButtons()
                fatalException (1)
            self.cups._end_operation()
            if getattr(self, '_cancelled', False) or getattr(self, '_op_abandoned', False) or getattr(self, 'device', None) is None:
                self._op_abandoned = False
                return
        if self.dialog_mode in ("class", "printer", "printer_with_uri", "duplicate"):
            if getattr(self, '_cancelled', False) or getattr(self, '_op_abandoned', False):
                self._op_abandoned = False
                return
            self.cups._begin_operation (_("modifying printer %s") % name)
            try:
                cupshelpers.activateNewPrinter (self.cups, name)
                self.cups.setPrinterLocation(name, location)
                self.cups.setPrinterInfo(name, info)
                self.cups.setPrinterShared(name, isShared)
            except cups.IPPError as e:
                (e, msg) = e.args
                self.show_IPP_Error(e, msg)
                self.cups._end_operation ()
                self.setNPButtons()
                return
            self.cups._end_operation ()
        elif self.dialog_mode == "device":
            self.btnNPApply.set_sensitive(False)
            if hasattr(self, 'btnNPCancel'):
                self.btnNPCancel.set_sensitive(False)
            if getattr(self.device, '_disabled_ipp_usb', None) is True:
                self._enable_and_resolve_disabled_ipp_usb_device()
            self._apply_ipp_usb_configuration()
            self.cups._begin_operation (_("modifying printer %s") % name)
            try:
                uri = self.getDeviceURI()
                self._run_blocking(self.cups.addPrinter, name, device=uri,
                                   spinner_text=_("Applying changes"))
            except cups.IPPError as e:
                (e, msg) = e.args
                self.show_IPP_Error(e, msg)
                self.cups._end_operation ()
                self.setNPButtons()
                return
            self.cups._end_operation ()
        elif self.dialog_mode == "ppd":
            if not ppd:
                ppd = self.ppd = self.getNPPPD()
                if not ppd:
                    # Go back to previous page to re-select driver.
                    self.nextNPTab(-1)
                    return

            self.cups._begin_operation (_("modifying printer %s") % name)
            # set ppd on server and retrieve it
            # cups doesn't offer a way to just download a ppd ;(=
            raw = False
            if isinstance(ppd, str):
                if self.rbtnChangePPDasIs.get_active():
                    # To use the PPD as-is we need to prevent CUPS copying
                    # the old options over.  Do this by setting it to a
                    # raw queue (no PPD) first.
                    try:
                        self.cups.addPrinter(name, ppdname='raw')
                    except cups.IPPError as e:
                        (e, msg) = e.args
                        self.show_IPP_Error(e, msg)
                try:
                    self.cups.addPrinter(name, ppdname=ppd)
                except cups.IPPError as e:
                    (e, msg) = e.args
                    self.show_IPP_Error(e, msg)
                    self.cups._end_operation ()
                    return

                try:
                    filename = self.cups.getPPD(name)
                    ppd = cups.PPD(filename)
                    os.unlink(filename)
                except cups.IPPError as e:
                    (e, msg) = e.args
                    if e == cups.IPP_NOT_FOUND:
                        raw = True
                    else:
                        self.show_IPP_Error(e, msg)
                        self.cups._end_operation ()
                        return
            else:
                # We have an actual PPD to upload, not just a name.
                if ((not self.rbtnChangePPDasIs.get_active()) and
                    isinstance (self.orig_ppd, cups.PPD)):
                    cupshelpers.copyPPDOptions(self.orig_ppd, ppd)
                else:
                    cupshelpers.setPPDPageSize(ppd, self.language[0])

                # write Installable Options to ppd
                for option in self.options.values():
                    option.writeback()

                try:
                    self.cups.addPrinter(name, ppd=ppd)
                except cups.IPPError as e:
                    (e, msg) = e.args
                    self.show_IPP_Error(e, msg)
                    self.cups._end_operation ()
                    return

            self.cups._end_operation ()

        elif self.dialog_mode == "download_driver":
            self.nextNPTab(0);

        self.NewPrinterWindow.hide()
        if self.dialog_mode in ["printer", "printer_with_uri", "duplicate", "class"]:
            self.emit ('printer-added', name)
        elif self.dialog_mode == "download_driver":
            self.emit ('driver-download-checked', self.installed_driver_files)
        else:
            self.emit ('printer-modified', name, self.orig_ppd != self.ppd)

        self.device = None
        self.printers = {}

def show_help():
    print ("\nThis is the test/debug mode of the new-printer dialog of " \
           "system-config-printer.\n\n"
           "Options:\n\n"
           "  --setup-printer URI\n"
           "            Select the (detected) CUPS device URI on start up\n"
           "            and run the new-printer wizard for it.\n\n"
           "  --devid   Supply a device ID which should be used for the\n"
           "            setup of the new printer with \"--setup-printer\".\n"
           "            This can be any printer's ID, so that driver \n"
           "            selection can be tested for printers which are not\n"
           "            physically available.\n")

if __name__ == '__main__':
    import getopt
    try:
        opts, args = getopt.gnu_getopt (sys.argv[1:], '',
                                        ['setup-printer=',
                                         'devid='])
    except getopt.GetoptError:
        show_help ()
        sys.exit (1)

    setup_printer = None
    devid = ""
    for opt, optarg in opts:
        if opt == '--setup-printer':
            setup_printer = optarg
        elif opt == '--devid':
            devid = optarg

    os.environ["SYSTEM_CONFIG_PRINTER_UI"] = "ui"
    import ppdippstr
    locale.setlocale (locale.LC_ALL, "")
    ppdippstr.init ()
    set_debugging (True)
    cupshelpers.set_debugprint_fn (debugprint)

    n = NewPrinterGUI ()
    def on_signal (*args):
        Gtk.main_quit ()

    n.connect ("printer-added", on_signal)
    n.connect ("printer-modified", on_signal)
    n.connect ("dialog-canceled", on_signal)
    if setup_printer is not None:
        n.init ("printer_with_uri", device_uri=setup_printer, devid=devid)
    else:
        n.init ("printer")
    Gtk.main ()
