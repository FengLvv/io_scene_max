# SPDX-FileCopyrightText: 2023-2026 Sebastian Schrand
#                         2017-2022 Jens M. Plonka
#                         2005-2018 Philippe Lagadec
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Import is based on using information from `olefile` IO source-code
# and the FreeCAD Autodesk 3DS Max importer ImportMAX.
#
# `olefile` (formerly OleFileIO_PL) is copyright Philippe Lagadec.
# (https://www.decalage.info)
#
# ImportMAX is copyright Jens M. Plonka.
# (https://www.github.com/jmplonka/Importer3D)

import io
import os
import re
import sys
import bpy
import math
import zlib
import array
import struct
import mathutils
from pathlib import Path
from typing import NamedTuple
from bpy_extras.node_shader_utils import PrincipledBSDFWrapper


###################
# DATA STRUCTURES #
###################

MAGIC = b'\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1'

MIN_FILE_SIZE = 1536
UNKNOWN_SIZE = 0x7FFFFFFF
MAXFILE_SIZE = 0x7FFFFFFFFFFFFFFF
MAXREGSECT = 0xFFFFFFFA  # (-6) maximum SECT
DIFSECT = 0xFFFFFFFC  # (-4) denotes a DIFAT sector in a FAT
FATSECT = 0xFFFFFFFD  # (-3) denotes a FAT sector in a FAT
ENDOFCHAIN = 0xFFFFFFFE  # (-2) end of a virtual stream chain
FREESECT = 0xFFFFFFFF  # (-1) unallocated sector
MAX_STREAM = 2  # element is a stream object
ROOT_STORE = 5  # element is a root storage

TYP_REFS = {0x9, 0x1040, 0x2034, 0x2035}
TYP_SHORT = {0x103, 0x105, 0x99C, 0x2500, 0x3005}
TYP_LINK = {0x1020, 0x1030, 0x1050, 0x1080, 0x3002, 0x4003}
TYP_NAME = {0x340, 0x456, 0x962, 0x10A0, 0x1010, 0x1230, 0x4001}
TYP_ARRAY = {0x102, 0x96A, 0x96B, 0x96C, 0x9ED, 0x2501, 0x2503, 0x2504, 0x2505, 0x2511}
PACKED_PRIMITIVE_PARAMETER_SIZE = struct.calcsize('<HIHHBff')
INVALID_NAME = re.compile('^[0-9].*')

FLOAT_POINT = 0x71F11549498702E7  # Float Wire
MATRIX_POS = 0xFFEE238A118F7E02  # Position XYZ
MATRIX_ROT = 0x3A90416731381913  # Rotation Wire
MATRIX_SCL = 0xFEEE238B118F7C01  # Scale XYZ
BONE = 0x2ECCA84028BF6E8D
EDIT_MESH = 0x00000000E44F10B3  # Editable Mesh
EDIT_POLY = 0x192F60981BF8338D  # Editable Poly
POLY_MESH = 0x000000005D21369A  # PolyMeshObject
LAYER_MTL = 0x8425554E65486584  # CoronaLayeredMtl
COPHY_MTL = 0x871517206912AB89  # CoronaPhysicalMtl
SURF_MTL = 0x62F74B4C7E73161F  # Standard Surface
SKIN_MTL = 0x44CFDE95bEC41C73  # CoronaSkinMtl
HAIR_MTL = 0xCA41F54622C05DD6  # CoronaHairMtl
RAYT_MTL = 0x329B106E27190FF4  # RaytraceMtl
PHYS_MTL = 0xDEADC0013D6B1CEC  # PhysicalMtl
CORO_MTL = 0x448931DD70BE6506  # CoronaMtl
ARCH_MTL = 0x4A16365470B05735  # ArchMtl
VRAY_MTL = 0x7034695C37BF3F2F  # VRayMtl
VTWO_MTL = 0x11731B4B6066686A  # VRay2SidedMtl
SHEL_MTL = 0x0000000046EE536A  # Shellac
DUMMY = 0x0000000000876234  # Dummy
LAYER = 0x1DBA1DF07E9858FE
POINT = 0x2013
PLANE = 0x77566F65081F1DFC  # Plane
CONE = 0x00000000A86C23DD  # Cone

SKIPPABLE = {
    0x0000000000001002: 'Camera',
    0x0000000000001011: 'Omni',
    0x0000000000001013: 'Free Direct',
    0x0000000000001020: 'Camera Target',
    0x0000000000001040: 'Line',
    0x0000000000001065: 'Rectangle',
    0x0000000000001097: 'Ellipse',
    0x0000000000001999: 'Circle',
    0x0000000000002013: 'Point',
    0x05622B0D69011E82: 'Compass',
    0x12A822FB76A11646: 'CV Surface',
    0x1EB3430074F93B07: 'Particle View',
    0x2ECCA84028BF6E8D: 'Bone',
    0x3BDB0E0C628140F6: 'VRayPlane',
    0x4E9B599047DB14EF: 'Slider',
    0x522E47057BF61478: 'Sky',
    0x5FD602DF3C5575A1: 'VRayLight',
}

CONFIG = []
CLS_DATA = []
DLL_DIR_LIST = []
CLS_DIR3_LIST = []
VID_PST_QUE = []
SCENE_LIST = []
META_DATA = []



def get_valid_name(name):
    if (INVALID_NAME.match(name)):
        return "_%s" % (name.encode('utf8'))
    return "%s" % (name.encode('utf8'))


def i8(data):
    return data if data.__class__ is int else data[0]


def i16(data, offset=0):
    return struct.unpack("<H", data[offset:offset + 2])[0]


def i32(data, offset=0):
    return struct.unpack("<I", data[offset:offset + 4])[0]


def get_byte(data, offset=0):
    size = offset + 1
    value = struct.unpack('<B', data[offset:size])[0]
    return value, size


def get_short(data, offset=0):
    size = offset + 2
    value = struct.unpack('<H', data[offset:size])[0]
    return value, size


def get_long(data, offset=0):
    size = offset + 4
    value = struct.unpack('<I', data[offset:size])[0]
    return value, size


def get_float(data, offset=0):
    size = offset + 4
    value = struct.unpack('<f', data[offset:size])[0]
    return value, size


def get_bytes(data, offset=0, count=1):
    size = offset + count
    values = struct.unpack('<' + 'B' * count, data[offset:size])
    return values, size


def get_shorts(data, offset=0, count=1):
    size = offset + count * 2
    values = struct.unpack('<' + 'H' * count, data[offset:size])
    return values, size


def get_longs(data, offset=0, count=1):
    size = offset + count * 4
    values = struct.unpack('<' + 'I' * count, data[offset:size])
    return values, size


def get_floats(data, offset=0, count=1):
    size = offset + count * 4
    values = struct.unpack('<' + 'f' * count, data[offset:size])
    return values, size


def _clsid(clsid):
    """Converts a CLSID to a readable string."""
    assert len(clsid) == 16
    if not clsid.strip(b"\0"):
        return ""
    return (("%08X-%04X-%04X-%02X%02X-" + "%02X" * 6) %
            ((i32(clsid, 0), i16(clsid, 4), i16(clsid, 6)) +
            tuple(map(i8, clsid[8:16]))))


###############
# DATA IMPORT #
###############

def is_maxfile(filename):
    """Test if file is a MAX OLE2 container."""
    if hasattr(filename, 'read'):
        header = filename.read(len(MAGIC))
        filename.seek(0)
    elif isinstance(filename, bytes) and len(filename) >= MIN_FILE_SIZE:
        header = filename[:len(MAGIC)]
    else:
        with open(filename, 'rb') as fp:
            header = fp.read(len(MAGIC))
    if header == MAGIC:
        return True
    else:
        return False


class MaxStream(io.BytesIO):
    """Returns an instance of the BytesIO class as read-only file object."""
    def __init__(self, fp, sect, size, offset, sectorsize, fat, filesize):
        if size == UNKNOWN_SIZE:
            size = len(fat) * sectorsize
        nb_sectors = (size + (sectorsize - 1)) // sectorsize

        data = []
        for i in range(nb_sectors):
            try:
                fp.seek(offset + sectorsize * sect)
            except:
                break
            sector_data = fp.read(sectorsize)
            data.append(sector_data)
            try:
                sect = fat[sect] & FREESECT
            except IndexError:
                break
        data = b"".join(data)
        if len(data) >= size:
            data = data[:size]
            self.size = size
        else:
            self.size = len(data)
        io.BytesIO.__init__(self, data)


class MaxFileDirEntry:
    """Directory Entry for a stream or storage."""
    STRUCT_DIRENTRY = '<64sHBBIII16sIQQIII'
    DIRENTRY_SIZE = 128
    assert struct.calcsize(STRUCT_DIRENTRY) == DIRENTRY_SIZE

    def __init__(self, entry, sid, maxfile):
        self.sid = sid
        self.maxfile = maxfile
        self.kids = []
        self.kids_dict = {}
        self.used = False
        (
            self.name_raw,
            self.namelength,
            self.entry_type,
            self.color,
            self.sid_left,
            self.sid_right,
            self.sid_child,
            clsid,
            self.dwUserFlags,
            self.createTime,
            self.modifyTime,
            self.isectStart,
            self.sizeLow,
            self.sizeHigh
        ) = struct.unpack(MaxFileDirEntry.STRUCT_DIRENTRY, entry)

        if self.namelength > 64:
            self.namelength = 64
        self.name_utf16 = self.name_raw[:(self.namelength - 2)]
        self.name = maxfile._decode_utf16_str(self.name_utf16)
        # print('DirEntry SID=%d: %s' % (self.sid, repr(self.name)))
        if maxfile.sectorsize == 512:
            self.size = self.sizeLow
        else:
            self.size = self.sizeLow + (int(self.sizeHigh) << 32)
        self.clsid = _clsid(clsid)
        self.is_minifat = False
        if self.entry_type in (ROOT_STORE, MAX_STREAM) and self.size > 0:
            if self.size < maxfile.minisectorcutoff \
                    and self.entry_type == MAX_STREAM:  # only streams can be in MiniFAT
                self.is_minifat = True
            else:
                self.is_minifat = False
            maxfile._check_duplicate_stream(self.isectStart, self.is_minifat)
        self.sect_chain = None

    def build_sect_chain(self, maxfile):
        if self.sect_chain:
            return
        if self.entry_type not in (ROOT_STORE, MAX_STREAM) or self.size == 0:
            return
        self.sect_chain = list()
        if self.is_minifat and not maxfile.minifat:
            maxfile.loadminifat()
        next_sect = self.isectStart
        while next_sect != ENDOFCHAIN:
            self.sect_chain.append(next_sect)
            if self.is_minifat:
                next_sect = maxfile.minifat[next_sect]
            else:
                next_sect = maxfile.fat[next_sect]

    def build_storage_tree(self):
        if self.sid_child != FREESECT:
            self.append_kids(self.sid_child)
            self.kids.sort()

    def append_kids(self, child_sid):
        if child_sid == FREESECT:
            return
        else:
            child = self.maxfile._load_direntry(child_sid)
            if child.used:
                return
            child.used = True
            self.append_kids(child.sid_left)
            name_lower = child.name.lower()
            self.kids.append(child)
            self.kids_dict[name_lower] = child
            self.append_kids(child.sid_right)
            child.build_storage_tree()

    def __eq__(self, other):
        return self.name == other.name

    def __lt__(self, other):
        return self.name < other.name

    def __ne__(self, other):
        return not self.__eq__(other)

    def __le__(self, other):
        return self.__eq__(other) or self.__lt__(other)


class ImportMaxFile:
    """Representing an interface for importing .max files."""
    def __init__(self, filename=None):
        self._filesize = None
        self.byte_order = None
        self.directory_fp = None
        self.direntries = None
        self.dll_version = None
        self.fat = None
        self.first_difat_sector = None
        self.first_dir_sector = None
        self.first_mini_fat_sector = None
        self.fp = None
        self.header_clsid = None
        self.header_signature = None
        self.mini_sector_shift = None
        self.mini_sector_size = None
        self.mini_stream_cutoff_size = None
        self.minifat = None
        self.minifatsect = None
        self.minisectorcutoff = None
        self.minisectorsize = None
        self.ministream = None
        self.minor_version = None
        self.nb_sect = None
        self.num_difat_sectors = None
        self.num_dir_sectors = None
        self.num_fat_sectors = None
        self.num_mini_fat_sectors = None
        self.reserved1 = None
        self.reserved2 = None
        self.root = None
        self.sector_shift = None
        self.sector_size = None
        self.transaction_signature_number = None
        if filename:
            self.open(filename)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _decode_utf16_str(self, utf16_str, errors='replace'):
        unicode_str = utf16_str.decode('UTF-16LE', errors)
        return unicode_str

    def open(self, filename):
        if hasattr(filename, 'read'):
            self.fp = filename
        elif isinstance(filename, bytes) and len(filename) >= MIN_FILE_SIZE:
            self.fp = io.BytesIO(filename)
        else:
            self.fp = open(filename, 'rb')
        filesize = 0
        self.fp.seek(0, os.SEEK_END)
        try:
            filesize = self.fp.tell()
        finally:
            self.fp.seek(0)
        self._filesize = filesize
        self._used_streams_fat = []
        self._used_streams_minifat = []
        header = self.fp.read(512)
        fmt_header = '<8s16sHHHHHHLLLLLLLLLL'
        header_size = struct.calcsize(fmt_header)
        header1 = header[:header_size]
        (
            self.header_signature,
            self.header_clsid,
            self.minor_version,
            self.dll_version,
            self.byte_order,
            self.sector_shift,
            self.mini_sector_shift,
            self.reserved1,
            self.reserved2,
            self.num_dir_sectors,
            self.num_fat_sectors,
            self.first_dir_sector,
            self.transaction_signature_number,
            self.mini_stream_cutoff_size,
            self.first_mini_fat_sector,
            self.num_mini_fat_sectors,
            self.first_difat_sector,
            self.num_difat_sectors
        ) = struct.unpack(fmt_header, header1)

        self.sector_size = 2**self.sector_shift
        self.mini_sector_size = 2**self.mini_sector_shift
        if self.mini_stream_cutoff_size != 0x1000:
            self.mini_stream_cutoff_size = 0x1000
        self.nb_sect = ((filesize + self.sector_size - 1) // self.sector_size) - 1

        # file clsid
        self.header_clsid = _clsid(header[8:24])
        self.sectorsize = self.sector_size  # i16(header, 30)
        self.minisectorsize = self.mini_sector_size   # i16(header, 32)
        self.minisectorcutoff = self.mini_stream_cutoff_size  # i32(header, 56)
        self._check_duplicate_stream(self.first_dir_sector)
        if self.num_mini_fat_sectors:
            self._check_duplicate_stream(self.first_mini_fat_sector)
        if self.num_difat_sectors:
            self._check_duplicate_stream(self.first_difat_sector)

        # Load file allocation tables
        self.loadfat(header)
        self.loaddirectory(self.first_dir_sector)
        self.minifatsect = self.first_mini_fat_sector

    def close(self):
        self.fp.close()

    def _check_duplicate_stream(self, first_sect, minifat=False):
        if minifat:
            used_streams = self._used_streams_minifat
        else:
            if first_sect in (DIFSECT, FATSECT, ENDOFCHAIN, FREESECT):
                return
            used_streams = self._used_streams_fat
        if first_sect in used_streams:
            pass
        else:
            used_streams.append(first_sect)

    def sector_array(self, sect):
        ary = array.array('I', sect)
        if sys.byteorder == 'big':
            ary.byteswap()
        return ary

    def loadfat_sect(self, sect):
        if isinstance(sect, array.array):
            fat1 = sect
        else:
            fat1 = self.sector_array(sect)
        isect = None
        for isect in fat1:
            isect = isect & FREESECT
            if isect == ENDOFCHAIN or isect == FREESECT:
                break
            sector = self.getsect(isect)
            nextfat = self.sector_array(sector)
            self.fat = self.fat + nextfat
        return isect

    def loadfat(self, header):
        sect = header[76:512]
        self.fat = array.array('I')
        self.loadfat_sect(sect)
        if self.num_difat_sectors != 0:
            nb_difat_sectors = (self.sectorsize // 4) - 1
            nb_difat = (self.num_fat_sectors - 109 + nb_difat_sectors - 1) // nb_difat_sectors
            isect_difat = self.first_difat_sector
            for i in range(nb_difat):
                sector_difat = self.getsect(isect_difat)
                difat = self.sector_array(sector_difat)
                self.loadfat_sect(difat[:nb_difat_sectors])
                isect_difat = difat[nb_difat_sectors]
        if len(self.fat) > self.nb_sect:
            self.fat = self.fat[:self.nb_sect]

    def loadminifat(self):
        stream_size = self.num_mini_fat_sectors * self.sector_size
        nb_minisectors = (self.root.size + self.mini_sector_size - 1) // self.mini_sector_size
        used_size = nb_minisectors * 4
        sect = self._open(self.minifatsect, stream_size, force_FAT=True).read()
        self.minifat = self.sector_array(sect)
        self.minifat = self.minifat[:nb_minisectors]

    def getsect(self, sect):
        try:
            self.fp.seek(self.sectorsize * (sect + 1))
        except:
            print('IndexError: Sector index out of range')
        sector = self.fp.read(self.sectorsize)
        return sector

    def loaddirectory(self, sect):
        self.directory_fp = self._open(sect, force_FAT=True)
        max_entries = self.directory_fp.size // 128
        self.direntries = [None] * max_entries
        root_entry = self._load_direntry(0)
        self.root = self.direntries[0]
        self.root.build_storage_tree()

    def _load_direntry(self, sid):
        if self.direntries[sid] is not None:
            return self.direntries[sid]
        self.directory_fp.seek(sid * 128)
        entry = self.directory_fp.read(128)
        self.direntries[sid] = MaxFileDirEntry(entry, sid, self)
        return self.direntries[sid]

    def _open(self, start, size=UNKNOWN_SIZE, force_FAT=False):
        if size < self.minisectorcutoff and not force_FAT:
            if not self.ministream:
                self.loadminifat()
                size_ministream = self.root.size
                self.ministream = self._open(self.root.isectStart,
                                             size_ministream, force_FAT=True)
            return MaxStream(fp=self.ministream, sect=start, size=size,
                             offset=0, sectorsize=self.minisectorsize,
                             fat=self.minifat, filesize=self.ministream.size)
        else:
            return MaxStream(fp=self.fp, sect=start, size=size,
                             offset=self.sectorsize, sectorsize=self.sectorsize,
                             fat=self.fat, filesize=self._filesize)

    def _find(self, filename):
        if isinstance(filename, str):
            filename = filename.split('/')
        node = self.root
        for name in filename:
            match = next((kid for kid in node.kids if kid.name.lower() == name.lower()), None)
            if match is None:
                raise OSError(f"MAX stream not found: {name}")
            node = match
        return node.sid

    def openstream(self, filename):
        sid = self._find(filename)
        entry = self.direntries[sid]
        return self._open(entry.isectStart, entry.size)


###################
# DATA PROCESSING #
###################

class MaxChunk(object):
    """Representing a chunk of a .max file."""
    __slots__ = "superid", "types", "level", "number", "size", "data"

    def __init__(self, superid, types, level, number, size, data=None):
        self.superid = superid
        self.types = types
        self.data = data
        self.number = 0
        self.level = 0
        self.size = 0
        
    def __str__(self):
        return "%s[%4x]%04X:%s" % ("" * self.level, self.number, self.types, self.data)


class ByteArrayChunk(MaxChunk):
    """A byte array of a .max chunk."""
    def __init__(self, superid, types, level, number, size, data):
        MaxChunk.__init__(self, superid, types, level, number, size, data)
        self.superid = superid
        self.children = []

    def get_first(self, types):
        return None

    def set(self, data, fmt, start, end):
        try:
            self.data = struct.unpack(fmt, data[start:end])
        except Exception as exc:
            self.data = data
            # print('\tStructError: %s' % exc)

    def set_string(self, data):
        try:
            self.data = data.decode('UTF-16LE')
        except:
            self.data = data.decode('UTF-8', 'replace')
        finally:
            self.data = data.decode('UTF-16LE', 'ignore')

    def set_meta_data(self, data):
        metadict = {}
        try:
            mdatazip = list(zip(*[iter(data.split(b'\x00\x00\x00'))]*2))
            metadata = list(filter(lambda tpl: b'' not in tpl, mdatazip))
            for mdata in metadata:
                header = mdata[0]
                imgkey = header[-1]
                mtitle = b''.join(mdata[1].split(b'\x00')).decode('UTF-8', 'ignore')
                if (len(header) > ROOT_STORE):
                    size = len(header[:-ROOT_STORE])
                    head = struct.unpack('<' + 'IH' * int(size / 6), header[:size])
                    meta = get_longs(header, size, len(header[size:]) // 4)[0]
                    print("  metadata: %s '%s'...%s" % (hex(head[-1]), imgkey, mtitle))
                    metakey = meta[0]
                    metadict[metakey] = [(head[0], head[1])]
                elif metadict and metakey:
                    metadict[metakey].insert(-imgkey, (imgkey, mtitle))
                    print("  imgpath: %s -> '%s: %s'" % (hex(metakey), imgkey, mtitle))
        except:
            self.data = data
            # print('\tStructError: %s' % exc)
        finally:
            self.data = metadict

    def set_data(self, data):
        if self.types in {0x1010, 0x2511}:
            self.raw_data = data
        if (self.types in TYP_NAME):
            self.set_string(data)
        elif (self.types in TYP_LINK):
            self.set(data, '<I', 0, len(data))
        elif (self.types in TYP_REFS):
            self.set(data, '<' + 'I' * int(len(data) / 4), 0, len(data))
        elif (self.types in TYP_SHORT):
            self.set(data, '<' + 'H' * int(len(data) / 2), 0, len(data))
        elif (self.types in TYP_ARRAY):
            self.set(data, '<' + 'f' * int(len(data) / 4), 0, len(data))
        elif (self.types == 0x2510):
            self.set(data, '<' + 'f' * int(len(data) / 4 - 1) + 'I', 0, len(data))
        else:
            self.data = data


class ClassIDChunk(ByteArrayChunk):
    """The class ID subchunk of a .max chunk."""
    def __init__(self, superid, types, level, number, size, data):
        MaxChunk.__init__(self, superid, types, level, number, size, data)
        self.superid = 0x5
        self.dll = None

    def set_data(self, data):
        if (self.types == 0x2042):
            self.set_string(data)  # ClsName
        elif (self.types == 0x2060):
            self.set(data, '<IQI', 0, 16)  # DllIndex, ID, SuperID
        else:
            self.data = ":".join("%02x" % (c) for c in data)


class DirectoryChunk(ByteArrayChunk):
    """The directory chunk of a .max file."""
    def __init__(self, superid, types, level, number, size, data):
        MaxChunk.__init__(self, superid, types, level, number, size, data)
        self.superid = 0x4

    def set_data(self, data):
        if (self.types in (0x2037, 0x2039)):
            self.set_string(data)


class ContainerChunk(MaxChunk):
    """A container chunk in a .max file wich includes byte arrays."""
    def __init__(self, superid, types, level, number, size, data, primReader=ByteArrayChunk):
        MaxChunk.__init__(self, superid, types, level, number, size, data)
        self.primReader = primReader
        self.superid = superid

    def __str__(self):
        return "%s[%4x]%04X" % ("" * self.level, self.number, self.types)

    def get_first(self, types):
        for child in self.children:
            if (child.types == types):
                return child
        return None

    def set_data(self, data):
        reader = ChunkReader()
        self.children = reader.get_chunks(self.superid, data, self.level + 1, ContainerChunk, self.primReader)


class SceneChunk(ContainerChunk):
    """The scene chunk of a .max file wich includes the relevant data for blender."""
    def __init__(self, superid, types, data, number, level, size, primReader=ByteArrayChunk):
        MaxChunk.__init__(self, superid, types, data, number, level, size)
        self.primReader = primReader
        self.superid = 0x2

    def __str__(self):
        return "%s[%4x]%s" % ("" * self.level, self.number, get_cls_name(self))

    def set_data(self, data):
        # print('Scene', "%s %s" % (hex(self.types), self))
        reader = ChunkReader()
        self.children = reader.get_chunks(self.superid, data, self.level + 1, SceneChunk, ByteArrayChunk)


class ChunkReader(object):
    """The chunk reader class for decoding the byte arrays."""
    def __init__(self, name=None):
        self.name = name

    def get_chunks(self, superid, data, level, conReader, primReader):
        chunks = []
        offset = 0
        if (len(data) > ROOT_STORE and level == 0):
            root, step = get_short(data, 0)
            long, step = get_long(data, step)
            print("  reading '%s'..." % self.name, len(data))
            if (root == 0x8B1F):
                long, step = get_long(data, step)
                if (long in (0xB000000, 0xA040000, 0x8000001E)):
                    data = zlib.decompress(data, zlib.MAX_WBITS | 32)
            elif (superid in (0xA, 0xB)):
                chunk = primReader(superid, root, level, 1, len(data), data)
                chunk.set_meta_data(data)
                return [chunk]
        while offset < len(data):
            offset, chunk = self.get_next_chunk(superid, data, offset, level,
                                                len(chunks), conReader, primReader)
            chunks.append(chunk)
        return chunks

    def get_next_chunk(self, superid, data, offset, level, number, conReader, primReader):
        header = 6
        typ, siz = struct.unpack("<Hi", data[offset:offset + header])
        chunksize = siz & UNKNOWN_SIZE
        if (siz == 0):
            siz, = struct.unpack("<q", data[offset + header:offset + header + 8])
            header += 8
            chunksize = siz & MAXFILE_SIZE
        if chunksize < header or offset + chunksize > len(data):
            raise ValueError(f"Invalid MAX chunk size at offset {offset}")
        if (siz < 0):
            chunk = conReader(superid, typ, level, number, chunksize, data, primReader)
        else:
            chunk = primReader(superid, typ, level, number, chunksize, data)
        chunkdata = data[offset + header:offset + chunksize]
        chunk.set_data(chunkdata)
        return offset + chunksize, chunk


class Mesh3d(object):
    """Editable Mesh and Editable Poly data in file order."""
    def __init__(self):
        self.verts = []
        self.edge_records = None
        self.faces = []
        self.maps = {}
        self.mats = []
        self.smoothing = []
        self.notes = []


class Material(object):
    """Representing a material chunk of a scene chunk."""
    def __init__(self):
        self.data = {}

    def set(self, name, value):
        self.data[name] = value

    def get(self, name, default=None):
        value = None
        if (name in self.data):
            value = self.data[name]
        if (value is None):
            return default
        return value


def get_node(index):
    if isinstance(index, tuple):
        index = index[0]
    global SCENE_LIST
    if SCENE_LIST and 0 <= index < len(SCENE_LIST[0].children):
        return SCENE_LIST[0].children[index]
    return None


def get_node_parent(node):
    parent = None
    if (node):
        chunk = node.get_first(0x0960)
        if (chunk and len(chunk.data) > 3):
            idx, offset = get_long(chunk.data, 0)
            parent = get_node(idx)
    return parent


def get_node_name(node):
    if (node):
        name = node.get_first(0x0962)
        if (name):
            return name.data
    return node.__class__.__name__


def get_class(chunk):
    global CLS_DIR3_LIST
    if chunk and (chunk.types < len(CLS_DIR3_LIST)):
        return CLS_DIR3_LIST[chunk.types]
    return None


def get_dll(chunk):
    global DLL_DIR_LIST
    dll = chunk.get_first(0x2060)
    if (dll):
        idx = dll.data[0]
        if (idx < len(DLL_DIR_LIST)):
            return DLL_DIR_LIST[idx]
    return None


def get_metadata(reference):
    if not isinstance(reference, bytes) or len(reference) not in (4, 16):
        return None
    if isinstance(META_DATA, dict):
        if len(reference) == 16:
            return META_DATA.get(reference)
        # Some shader layouts store a single GUID word. Use it only if unambiguous.
        matches = {path for uid, path in META_DATA.items() if reference in (uid[:4], uid[-4:])}
        return matches.pop() if len(matches) == 1 else None
    index = int.from_bytes(reference[-4:], 'little')
    pathdata = META_DATA[0].data if META_DATA else None
    if pathdata:
        pathname = pathdata.get(index)
        if pathname is None:
            for key, uid in pathdata.items():
                if len(uid) > 2 and index in uid[2]:
                    return uid[0][1]
        else:
            return pathname[0][1]
    # Not found: None, not the whole table (Path(dict) dropped all of a material's maps).
    return None


def get_guid(chunk):
    clid = get_class(chunk)
    if (clid):
        guid = clid.get_first(0x2060)
        if guid is not None:
            return guid.data[1]
    return chunk.types if chunk else 0


def get_super_id(chunk):
    clid = get_class(chunk)
    if (clid):
        suid = clid.get_first(0x2060)
        if suid is not None:
            return suid.data[2]
    return 0x0


def get_cls_name(chunk):
    if chunk is None:
        return "No object data"
    clid = get_class(chunk)
    if (clid and clid.get_first(0x2042)):
        cls_name = clid.get_first(0x2042).data
        try:
            return "'%s'" % (cls_name)
        except:
            return "'%r'" % (cls_name)
    return u"%04X" % (chunk.types)


def get_references(chunk):
    references = []
    if chunk is None:
        return references
    refs = chunk.get_first(0x2034)
    if (refs):
        references = [get_node(idx) for idx in refs.data]
    return references


def get_reference(chunk):
    references = {}
    if chunk is None:
        return references
    refs = chunk.get_first(0x2035)
    if (refs):
        offset = 1
        while offset + 1 < len(refs.data):
            key = refs.data[offset]
            offset += 1
            idx = refs.data[offset]
            offset += 1
            references[key] = get_node(idx)
    return references


def read_chunks(maxfile, name, conReader=ContainerChunk, primReader=ByteArrayChunk, superId=None):
    with maxfile.openstream(name) as file:
        scene = file.read()
        reader = ChunkReader(name)
        return reader.get_chunks(superId, scene, 0, conReader, primReader)


def read_class_data(maxfile, filename):
    global CLS_DATA
    CLS_DATA = read_chunks(maxfile, 'ClassData', superId=6)


def read_class_directory(maxfile, filename):
    global CLS_DIR3_LIST
    try:
        CLS_DIR3_LIST = read_chunks(maxfile, 'ClassDirectory3', ContainerChunk, ClassIDChunk)
    except:
        CLS_DIR3_LIST = read_chunks(maxfile, 'ClassDirectory', ContainerChunk, ClassIDChunk)
    for clsdir in CLS_DIR3_LIST:
        clsdir.dll = get_dll(clsdir)


def read_config(maxfile, filename):
    global CONFIG
    CONFIG = read_chunks(maxfile, 'Config', superId=7)


def read_directory(maxfile, filename):
    global DLL_DIR_LIST
    DLL_DIR_LIST = read_chunks(maxfile, 'DllDirectory', ContainerChunk, DirectoryChunk)


def read_video_postqueue(maxfile, filename):
    global VID_PST_QUE
    VID_PST_QUE = read_chunks(maxfile, 'VideoPostQueue', superId=8)


def calc_point(data):
    points = []
    long, offset = get_long(data, 0)
    while (offset < len(data)):
        val, offset = get_long(data, offset)
        flt, offset = get_floats(data, offset, 3)
        points.extend(flt)
    return points


def calc_point_float(data):
    points = []
    long, offset = get_long(data, 0)
    while (offset < len(data)):
        flt, offset = get_floats(data, offset, 3)
        points.extend(flt)
    return points


def get_poly_faces(chunk):
    data = chunk.data
    count, offset = get_long(data, 0)
    faces = []
    materials = []
    smoothing = []
    for _ in range(count):
        degree, offset = get_long(data, offset)
        if degree * 4 + 2 > len(data) - offset:
            raise ValueError("Invalid Editable Poly face degree")
        vertices, offset = get_longs(data, offset, degree)
        flags, offset = get_short(data, offset)
        if flags & 0x01:
            _, offset = get_long(data, offset)
        material, offset = get_short(data, offset) if flags & 0x08 else (0, offset)
        group, offset = get_long(data, offset) if flags & 0x10 else (0, offset)
        if flags & 0x20:
            offset += 8 * max(0, degree - 3)
            if offset > len(data):
                raise ValueError("Incomplete Editable Poly triangulation")
        faces.append(vertices)
        materials.append(material)
        smoothing.append(group)
    return faces, materials, smoothing


def get_point(floatval, default=0.0):
    uid = get_guid(floatval)
    if (uid == 0x2007):  # Bezier-Float
        flv = floatval.get_first(0x7127)
        if (flv):
            try:
                return flv.get_first(0x2501).data[0]
            except:
                print("SyntaxError: %s - assuming 0.0!\n" % (floatval))
        return default
    if (uid == FLOAT_POINT):  # Float Wire
        flv = get_references(floatval)[0]
        return get_point(flv)
    else:
        return default


def get_point_3d(chunk, default=0.0):
    floats = []
    if (chunk):
        refs = get_references(chunk)
        for fl in refs:
            flt = get_point(fl, default)
            if (fl is not None):
                floats.append(flt)
    return floats


def get_point_array(values):
    verts = []
    if len(values) >= 4:
        count, offset = get_long(values, 0)
        while (count > 0):
            floats, offset = get_floats(values, offset, 3)
            verts.extend(floats)
            count -= 1
    return verts


def get_mesh_polys(data):
    count = i32(data)
    end = 4 + count * 20
    if len(data) < end:
        raise ValueError("Incomplete Editable Mesh face buffer")
    polygons = []
    mats = []
    smoothing = []
    for a, b, c, group, flags in struct.iter_unpack("<IIIII", memoryview(data)[4:end]):
        polygons.append((a, b, c))
        mats.append(flags >> 16)
        smoothing.append(group)
    return polygons, mats, smoothing


def get_face_chunks(chunk):
    facechunk = chunk.get_first(0x0110)
    if facechunk is None:
        return (), 0
    matlchunk = chunk.get_first(0x0130)
    size, step = get_long(facechunk.data)
    if size * 4 > len(facechunk.data) - step:
        return (), 0
    face, step = get_longs(facechunk.data, step, size)
    matid = get_short(matlchunk.data)[0] if matlchunk else 0
    return face, matid


def get_poly_data(chunk):
    offset = 0
    polylist = []
    data = chunk.data
    while (offset < len(data)):
        count, offset = get_long(data, offset)
        if count * 4 > len(data) - offset:
            raise ValueError("Incomplete polygon index buffer")
        points, offset = get_longs(data, offset, count)
        polylist.append(points)
    return polylist


def get_poly_loops(chunk):
    looplist = []
    materials = []
    data = chunk.data
    _, offset = get_long(data)
    while offset < len(data):
        material_flags, offset = get_long(data, offset)
        point, offset = get_longs(data, offset, 2)
        (lp, sp), offset = get_longs(data, offset, 2)
        _, offset = get_long(data, offset)
        loops = (*point, lp) if sp == FREESECT else point + (lp, sp)
        looplist.append(loops)
        materials.append(material_flags >> 16)
    return looplist, materials


def get_uvw_coords(chunk):
    data = chunk.data
    count = i32(data)
    if len(data) != 4 + count * 12:
        raise ValueError("Invalid map face buffer size")
    return list(struct.iter_unpack("<III", memoryview(data)[4:]))


def read_mesh_maps(mesh, chunks, channel_types, coord_type, face_type,
                   read_coords, read_faces, default_channel=None):
    channel = default_channel
    coordinates = None
    faces = None

    def save_channel():
        if channel is None or (coordinates is None and faces is None):
            return
        if coordinates is None or faces is None:
            mesh.notes.append(f"Map channel {channel} has incomplete data")
            return
        try:
            mesh.maps[channel] = read_coords(coordinates.data), read_faces(faces)
        except (struct.error, ValueError) as exc:
            mesh.notes.append(f"Map channel {channel}: {exc}")

    for chunk in chunks:
        if chunk.types in channel_types:
            save_channel()
            channel = struct.unpack_from("<i", chunk.data)[0] if len(chunk.data) >= 4 else None
            coordinates = faces = None
        elif chunk.types == coord_type:
            coordinates = chunk
        elif chunk.types == face_type:
            faces = chunk
    save_channel()


def get_property(properties, idx):
    for child in properties.children:
        if len(child.data) > 5 and not isinstance(child.data, tuple):
            if (get_short(child.data, 0)[0] == idx):
                return child
    return None


class BitmapTexture(NamedTuple):
    path: str
    scale: tuple[float, float] | None = None
    notes: tuple[str, ...] = ()
    channel: int = 1


def bitmap_texture(path, chunk, placement):
    # Classic Bitmap's Standard UV Generator stores placement in a ParamBlock.
    if get_guid(chunk) != 0x0240 or get_super_id(placement) != 0x0C20:
        return BitmapTexture(path)

    def scalar(chunk_type, default):
        field = placement.get_first(chunk_type)
        return get_long(field.data)[0] if field and isinstance(field.data, bytes) and len(field.data) == 4 else default

    flags = scalar(0x9002, 3)
    if scalar(0x9005, 0) or scalar(0x9009, 4) != 4:
        return BitmapTexture(path, notes=('Bitmap projection was approximated with active UVs',))
    if flags & 0x08000000:
        return BitmapTexture(path, notes=('Bitmap placement mode was approximated with active UVs',))
    channel = scalar(0x900B, 1)
    notes = []
    if not 1 <= channel <= 99:
        notes.append(f'Invalid Bitmap map channel {channel}; used active UVs')
        channel = 1
    if (flags & 0x3F) != 3:
        notes.append('Bitmap wrapping or noise was approximated with standard repeat')

    references = get_references(placement)
    params = references[0] if references else None
    if get_guid(params) != 0x08:
        return BitmapTexture(path, notes=tuple(notes), channel=channel)
    version = params.get_first(5)
    if not version or version.data != b'\x06\x00':
        return BitmapTexture(path, notes=tuple(notes), channel=channel)
    values = {}
    for parameter in params.children:
        if not parameter.children:
            continue
        index = parameter.get_first(3)
        if not index or not isinstance(index.data, bytes) or len(index.data) != 4:
            continue
        index = get_long(index.data)[0]
        if index > 6:
            continue
        field = parameter.get_first(0x0100)
        if field and isinstance(field.data, bytes) and len(field.data) == 4:
            value = get_float(field.data)[0]
            if math.isfinite(value):
                values[index] = value
            else:
                notes.append('Invalid Bitmap placement value was skipped')
        else:
            notes.append('Driven Bitmap placement was approximated with static UVs')
    if any(values.get(index, 0.0) for index in (0, 1, 4, 5, 6)):
        notes.append('Bitmap offset or rotation was approximated with unshifted UVs')
    scale = (values.get(2, 1.0), values.get(3, 1.0))
    return BitmapTexture(path, scale if scale != (1.0, 1.0) else None, tuple(dict.fromkeys(notes)), channel)


def get_bitmap(chunk):
    if (chunk is not None):
        pathstring = matlib = None
        parameters = get_references(chunk)
        if (len(parameters) >= 2) and parameters[1]:
            custom = parameters[1].get_first(0x3)
            if (custom is not None):
                pathchunk = custom.get_first(0x1230)
                pathlink = custom.get_first(0x1260)
                if (pathchunk and pathchunk.data):
                    pathstring = pathchunk.data
                elif (pathlink and pathlink.children):
                    matlib = pathlink.children[0]
            else:
                references = get_references(parameters[1])
                for reference in references:
                    if reference is not None:
                        for ref in reference.children:
                            imglink = ref.get_first(0x1260)
                            if imglink and imglink.children:
                                matlib = imglink.children[0]
                if matlib is None:
                    for block in parameters[1].children:
                        if (block.children and get_guid(block) == 0x3333):
                            matlib = block.children[0]
        if (matlib and isinstance(matlib.data, bytes) and len(matlib.data) >= 4):
            pathstring = get_metadata(matlib.data) or pathstring
        if isinstance(pathstring, str) and pathstring:
            return bitmap_texture(pathstring, chunk, parameters[0] if parameters else None)
    return None


def get_texmap(chunk):
    parameters = get_references(chunk)
    if not parameters:
        return None
    attributes = get_references(parameters[0])
    if len(attributes) < 2:
        return None
    properties = get_references(attributes[1])
    for prop in properties:
        if prop is None:
            continue
        propname = next(
            (pc.data.decode("UTF-16", "ignore") for pc in prop.children if pc.types == 1), None)
        if propname == "filename":
            view = next(
                (ck.children[3] for ck in prop.children if ck.types == 3 and len(ck.children) > 3), None)
            if view and view.children:
                path = get_metadata(view.children[0].data)
                return path if isinstance(path, str) and path else None
    return None


def get_material_name(reference):
    mtlname = ""
    name_chunk = reference.get_first(0x100)
    if name_chunk:
        split_data = name_chunk.data.split(b'@')
        if len(split_data) >= 2:
            splitname = b''.join(split_data[1].split(b'\x00'))
            mtlname = splitname.decode("UTF-8", "ignore")
    return mtlname


def get_rgb(colors, idx):
    prop = get_property(colors, idx)
    if (prop is not None):
        siz = len(prop.data) - 16
        rgb, offset = get_floats(prop.data, siz, 3)
        return (rgb[0], rgb[1], rgb[2])
    return None


def get_color(colors, idx):
    prop = get_property(colors, idx)
    if (prop is not None):
        siz = len(prop.data) - 12
        col, offset = get_floats(prop.data, siz, 3)
        return (col[0], col[1], col[2])
    return None


def get_value(value, idx):
    prop = get_property(value, idx)
    if (prop is not None):
        siz = len(prop.data) - 4
        val, offset = get_float(prop.data, siz)
        return val
    return None


def get_parameter(values, fmt):
    if (fmt == 0x1):
        siz = len(values.data) - 12
        para, offset = get_floats(values.data, siz, 3)
    else:
        siz = len(values.data) - 4
        para, offset = get_float(values.data, siz)
    return para


def get_standard_material(refs):
    material = None
    try:
        if (len(refs) > 2):
            texmap = refs[1]
            colors = refs[2]
            material = Material()
            parameter = get_references(colors)[0]
            bitmap = get_bitmap(get_reference(texmap).get(3))
            glossmap = get_bitmap(get_reference(texmap).get(7))
            transmap = get_bitmap(get_reference(texmap).get(13))
            normalmap = get_bitmap(get_reference(texmap).get(17))
            material.set('ambient', get_color(parameter, 0x00))
            material.set('diffuse', get_color(parameter, 0x01))
            material.set('specular', get_color(parameter, 0x02))
            material.set('shinines', get_value(parameter, 0x0B))
            material.set('emissive', get_color(parameter, 0x08))
            parablock = refs[4]  # ParameterBlock2
            material.set('glossines', get_value(parablock, 0x02))
            material.set('metallic', get_value(parablock, 0x05))
            material.set('refraction', get_value(parablock, 0x06))
            material.set('opacity', get_value(parablock, 0x01))
            if (bitmap is not None):
                material.set('bitmap', bitmap)
            if (glossmap is not None):
                material.set('glossmap', glossmap)
            if (transmap is not None):
                material.set('transmap', transmap)
            if (normalmap is not None):
                material.set('normalmap', normalmap)
    except Exception as exc:
        print("\t'StandardMtl' Error:", exc)
    return material


def get_standard_surface(arnold):
    if len(arnold) < 2:
        return None
    material = Material()
    colors = {'base_color': 'diffuse', 'specular_color': 'specular', 'emission_color': 'emissive'}
    values = {
        'specular_roughness': 'roughness', 'diffuse_roughness': 'diffuse_roughness',
        'specular': 'glossines', 'metalness': 'metallic', 'opacity': 'opacity',
        'specular_IOR': 'refraction', 'transmission': 'transmission', 'emission': 'emission_strength',
    }
    images = {
        'base_color': 'bitmap', 'specular_color': 'glossmap', 'specular_roughness': 'shinmap',
        'diffuse_roughness': 'diffuse_roughness_map', 'opacity': 'transmap', 'normal': 'normalmap',
        'metalness': 'metalmap', 'transmission': 'transmission_map',
        'emission_color': 'emission_map', 'emission': 'emission_strength_map',
    }
    for shade in get_references(arnold[1]):
        if shade is None:
            continue
        try:
            name = next((part.data.decode('UTF-16LE', 'ignore').strip('\x00\ufeff')
                         for part in shade.children if part.types == 1), '')
            param, separator, output = name.partition('.')
            if separator and output == 'shader' and param in images:
                refs = get_references(shade)
                path = get_texmap(refs[0]) if refs else None
                if path:
                    material.set(images[param], path)
                elif refs:
                    material.data.setdefault('notes', []).append(f'Unsupported Arnold shader input {param}')
                continue

            value_chunk = shade.get_first(3) if param in colors or param in values else None
            if value_chunk and not separator:
                if param in colors:
                    material.set(colors[param], get_parameter(value_chunk, 1))
                else:
                    material.set(values[param], get_parameter(value_chunk, 2))
        except (AttributeError, IndexError, TypeError, struct.error) as exc:
            material.data.setdefault('notes', []).append(f'Cannot read Arnold shader input: {exc}')
    if material.get('roughness') is None:
        material.set('roughness', material.get('diffuse_roughness'))
    if material.get('shinmap') is None:
        material.set('shinmap', material.get('diffuse_roughness_map'))
    return material


def get_physical_material(phys):
    material = None
    try:
        colors = phys[0]
        material = Material()
        textures = get_reference(colors)

        def slot_map(key):
            # Each map on its own, so one unreadable map doesn't drop the others.
            try:
                return get_bitmap(textures.get(key))
            except Exception as exc:
                print("\t'PhysicalMtl' map %d Error:" % key, exc)
                return None
        bitmap = slot_map(1)
        glossmap = slot_map(2)
        shinmap = slot_map(4)
        normalmap = slot_map(21)
        transmap = slot_map(24)
        material.set('diffuse', get_rgb(colors, 0x02))
        reflectivity = get_value(colors, 0x03)
        if reflectivity is not None:
            material.set('glossines', 0.5 * reflectivity)
        roughness = get_value(colors, 0x04)
        invert_roughness = get_property(colors, 0x05)
        if roughness is not None:
            if invert_roughness and get_long(invert_roughness.data, len(invert_roughness.data) - 4)[0]:
                roughness = 1.0 - roughness
            material.set('roughness', roughness)
        material.set('metallic', get_value(colors, 0x06))
        material.set('specular', get_rgb(colors, 0x0A))
        material.set('transmission', get_value(colors, 0x1E))
        material.set('refraction', get_value(colors, 0x21))
        material.set('emissive', get_rgb(colors, 0x33))
        material.set('emission_strength', get_value(colors, 0x32))
        # Prefer the saved path and fall back to the .max directory.
        if (bitmap is not None):
            material.set('bitmap', bitmap)
        if (glossmap is not None):
            material.set('glossmap', glossmap)
        if (shinmap is not None):
            material.set('shinmap', shinmap)
        if (transmap is not None):
            material.set('transmap', transmap)
        if (normalmap is not None):
            material.set('normalmap', normalmap)
    except Exception as exc:
        print("\t'PhysicalMtl' Error:", exc)
    return material


def get_raytrace_material(rays):
    material = None
    try:
        if (len(rays) >= 2):
            colors = rays[0]
            texmap = rays[2]
            values = rays[5]
            material = Material()
            parameter = get_references(texmap)[0]
            attributes = get_references(parameter)[0]
            properties = get_references(attributes)
            for color in colors.children:
                if (color.types == 0x2) and color.get_first(0x3).data[0] == 0:
                    material.set('ambient', color.get_first(0x102).data)
                if (color.types == 0x2) and color.get_first(0x3).data[0] == 3:
                    material.set('diffuse', color.get_first(0x102).data)
                if (color.types == 0x2) and color.get_first(0x3).data[0] == 7:
                    material.set('emissive', color.get_first(0x102).data)
                if (color.types == 0x2) and color.get_first(0x3).data[0] == 14:
                    material.set('specular', color.get_first(0x102).data)
            material.set('shinines', get_value(values, 0x01))
            material.set('metallic', get_value(values, 0x02))
            material.set('glossines', get_value(values, 0x03))
            material.set('opacity', 1.0 - get_value(values, 0x04))
    except Exception as exc:
        print("\t'RaytraceMtl' Error:", exc)
    return material


def get_vray_material(vray):
    material = Material()
    try:
        parameter = vray.get(1)
        bitmap = get_bitmap(vray.get(7))
        shinmap = get_bitmap(vray.get(8))
        glossmap = get_bitmap(vray.get(11))
        transmap = get_bitmap(vray.get(19))
        normal = get_references(vray.get(10))
        material.set('diffuse', get_color(parameter, 0x01))
        material.set('specular', get_color(parameter, 0x02))
        material.set('shinines', get_value(parameter, 0x03))
        material.set('emissive', get_color(parameter, 0x33))
        material.set('glossines', get_value(parameter, 0x06))
        material.set('metallic', get_value(parameter, 0x19))
        material.set('refraction', get_value(parameter, 0x09))
        material.set('opacity', 1.0 - get_value(parameter, 0x1D))
        if (bitmap is not None):
                material.set('bitmap', bitmap)
        if (shinmap is not None):
                material.set('shinmap', shinmap)
        if (glossmap is not None):
                material.set('glossmap', glossmap)
        if (transmap is not None):
                material.set('transmap', transmap)
        if (normal and len(normal) > 0):
            material.set('strength', get_value(parameter, 0x06))
            refs = get_references(normal[0])
            if refs:
                normalmap = get_bitmap(refs[0])
                if (normalmap is not None):
                    material.set('normalmap', normalmap)
    except Exception as exc:
        print("\t'VrayMtl' Error:", exc)
    return material


def get_corona_material(mtl):
    material = Material()
    try:
        corona = mtl[0].children
        parameter = get_reference(mtl[0])
        bitmap = get_bitmap(parameter.get(0))
        shinmap = get_bitmap(parameter.get(1))
        glossmap = get_bitmap(parameter.get(2))
        transmap = get_bitmap(parameter.get(5))
        normal = get_references(parameter.get(6))
        material.set('diffuse', get_parameter(corona[0x03], 1))
        material.set('specular', get_parameter(corona[0x05], 1))
        material.set('shinines', get_parameter(corona[0x0D], 2))
        material.set('emissive', get_parameter(corona[0x08], 1))
        material.set('glossines', get_parameter(corona[0x0A], 2))
        material.set('metallic', get_parameter(corona[0x0E], 2))
        material.set('refraction', get_parameter(corona[0x3F], 2))
        material.set('opacity', 1.0 - get_parameter(corona[0x0B], 2))
        if (bitmap is not None):
                material.set('bitmap', bitmap)
        if (shinmap is not None):
                material.set('shinmap', shinmap)
        if (glossmap is not None):
                material.set('glossmap', glossmap)
        if (transmap is not None):
                material.set('transmap', transmap)
        if (normal and len(normal) > 0):
            values = normal[0].children
            refs = get_references(normal[0])
            if refs:
                normalmap = get_bitmap(refs[0])
                material.set('strength', get_parameter(values[0x03], 2))
                if (normalmap is not None):
                    material.set('normalmap', normalmap)
    except Exception as exc:
        print("\t'CoronaMtl' Error:", exc)
    return material


def get_skinhair_material(mtl):
    material = Material()
    try:
        corona = mtl[0].children
        parameter = get_reference(mtl[0])
        bitmap = get_bitmap(parameter.get(0))
        shinmap = get_bitmap(parameter.get(1))
        glossmap = get_bitmap(parameter.get(5))
        transmap = get_bitmap(parameter.get(2))
        normal = get_references(parameter.get(6))
        material.set('diffuse', get_parameter(corona[0x03], 1))
        material.set('specular', get_parameter(corona[0x0A], 1))
        material.set('shinines', get_parameter(corona[0x0C], 2))
        material.set('glossines', get_parameter(corona[0x08], 2))
        material.set('refraction', get_parameter(corona[0x0B], 2))
        material.set('opacity', 1.0 - get_parameter(corona[0x15], 2))
        if (bitmap is not None):
                material.set('bitmap', bitmap)
        if (shinmap is not None):
                material.set('shinmap', shinmap)
        if (glossmap is not None):
                material.set('glossmap', glossmap)
        if (transmap is not None):
                material.set('transmap', transmap)
        if (normal and len(normal) > 0):
            values = normal[0].children
            refs = get_references(normal[0])
            if refs:
                normalmap = get_bitmap(refs[0])
                material.set('strength', get_parameter(values[0x03], 2))
                if (normalmap is not None):
                    material.set('normalmap', normalmap)
    except Exception as exc:
        print("\t'CoronaSkinMtl' Error:", exc)
    return material


def get_corophysical_material(mtl):
    material = Material()
    try:
        corona = mtl[0].children
        parameter = get_reference(mtl[0])
        ambient = get_references(parameter.get(0))
        color = get_references(parameter.get(2))
        bitmap = get_bitmap(ambient[0]) if ambient else None
        if bitmap is None:
            bitmap = get_bitmap(parameter.get(0))
        shinmap = get_bitmap(parameter.get(18))
        specmap = get_bitmap(get_reference(color[0]).get(0)) if color else None
        normal = get_references(parameter.get(20))
        material.set('diffuse', get_parameter(corona[0x52], 1))
        material.set('specular', get_parameter(corona[0x09], 1))
        material.set('shinines', 1.0 - get_parameter(corona[0x0F], 2))
        material.set('glossines', get_parameter(corona[0x3B], 2))
        material.set('metallic', get_parameter(corona[0x56], 2))
        material.set('refraction', get_parameter(corona[0x1B], 2))
        material.set('opacity', get_parameter(corona[0x36], 2))
        if (bitmap is not None):
            material.set('bitmap', bitmap)
        if (shinmap is not None):
            material.set('shinmap', shinmap)
        if (specmap is not None):
            material.set('glossmap', specmap)
        if (normal and len(normal) > 0):
            values = normal[0].children
            material.set('strength', get_parameter(values[0x03], 2))
            refs = get_references(normal[0])
            if refs:
                normalmap = get_bitmap(refs[0])
                if (normalmap is not None):
                    material.set('normalmap', normalmap)
    except Exception as exc:
        print("\t'CoronaPhysicalMtl' Error:", exc)
    return material


def get_legacy_material(mtl):
    material = None
    try:
        if (len(mtl) > 1):
            colors = mtl[0]
            texmap = mtl[1]
            material = Material()
            color = colors.children
            parameter = get_reference(texmap)
            bitmap = parameter.get(3)
            material.set('ambient', color[2].get_first(0x102).data)
            material.set('diffuse', color[3].get_first(0x102).data)
            material.set('specular', color[4].get_first(0x102).data)
            material.set('glossines', get_float(color[5].get_first(0x100).data)[0])
            material.set('shinines', 1.0 - get_float(color[6].get_first(0x100).data)[0])
            material.set('opacity', 1.0 - get_float(color[7].get_first(0x100).data)[0])
            if (bitmap is not None):
                texchunk = bitmap.get_first(0x5010)
                if texchunk:
                    namechunk = texchunk.get_first(0x1230)
                    if namechunk:
                        material.set('bitmap', namechunk.data)
    except:
        pass
    return material


def get_arch_material(ad):
    material = Material()
    try:
        material.set('diffuse', get_rgb(ad, 0x1A))
        material.set('specular', get_color(ad, 0x05))
        material.set('shinines', get_value(ad, 0x0B))
    except:
        pass
    return material


def parse_material(mat):
    material = mtl_id = mtl_name = None
    if (mat is not None):
        uid = get_guid(mat)
        if (uid == 0x0002):  # Standard
            mtl_id = mat.get_first(0x4000)
            refs = get_references(mat)
            material = get_standard_material(refs)
        elif (uid == 0x0006):  # Legacy
            mtl_id = mat.get_first(0x4000)
            refs = get_references(mat)
            material = get_legacy_material(refs)
        elif (uid == VRAY_MTL):  # VRayMtl
            mtl_id = mat.get_first(0x5431)
            refs = get_reference(mat)
            if refs:
                material = get_vray_material(refs)
        elif (uid == CORO_MTL):  # CoronaMtl
            mtl_id = mat.get_first(0x0FA0)
            refs = get_references(mat)
            material = get_corona_material(refs)
        elif (uid == PHYS_MTL):  # PhysicalMtl
            id_chunk = mat.get_first(0x100)
            name_chunk = id_chunk.get_first(0x4001) if id_chunk else None
            mtl_name = name_chunk.data if name_chunk else None
            refs = get_references(mat)
            material = get_physical_material(refs)
        elif (uid == RAYT_MTL):  # RaytraceMtl
            mtl_name = get_material_name(mat)
            refs = get_references(mat)
            material = get_raytrace_material(refs)
        elif (uid == SURF_MTL):  # StandardSurface
            mtl_name = get_material_name(mat)
            refs = get_references(mat)
            shaders = get_references(refs[0])
            material = get_standard_surface(shaders)
        elif (uid in {HAIR_MTL, SKIN_MTL}):  # CoronaSkinMtl
            mtl_id = mat.get_first(0x0FA0)
            refs = get_references(mat)
            material = get_skinhair_material(refs)
        elif (uid == COPHY_MTL):  # CoronaPhysicalMtl
            refs = get_references(mat)
            mtl_id = mat.get_first(0x0FA0)
            material = get_corophysical_material(refs)
        elif (uid == ARCH_MTL):  # Arch
            mtl_name = get_material_name(mat)
            refs = get_references(mat)
            material = get_arch_material(refs[0])
    if not mtl_name and mtl_id and mtl_id.children:
        mtl_name = mtl_id.children[0].data
    return material, mtl_name or get_material_name(mat) or get_cls_name(mat)


_imported_materials = {}
_texture_paths = {}
_texture_trees = {}
_texture_image_variants = {}


def reset_material_import():
    _imported_materials.clear()
    _texture_paths.clear()
    _texture_trees.clear()
    _texture_image_variants.clear()


def texture_matches(paths, name, tile_pattern):
    if tile_pattern is None:
        return {path for path in paths if path.name.casefold() == name.casefold() and path.is_file()}
    groups = set()
    for path in paths:
        match = tile_pattern.fullmatch(path.name)
        if match and 1001 <= int(match[1]) <= 2000 and path.is_file():
            start, end = match.span(1)
            groups.add(path.with_name(f'{path.name[:start]}<UDIM>{path.name[end:]}'))
    return groups


def find_texture(filename, texname, search):
    directory = Path(filename).absolute().parent
    texpath = Path(texname.replace('\\', '/'))
    key = directory, str(texpath), search
    if key in _texture_paths:
        return _texture_paths[key]

    absolute = texpath.is_absolute()
    windows_absolute = bool(re.match(r'^[A-Za-z]:[/\\]', texname))
    candidates = []
    if absolute:
        candidates.append(texpath)
    elif not windows_absolute:
        candidates.append(directory / texpath)
    candidates.append(directory / texpath.name)
    candidates = tuple(dict.fromkeys(candidates))
    tile_pattern = None
    if texpath.name.count('<UDIM>') == 1:
        expression = re.escape(texpath.name).replace(re.escape('<UDIM>'), r'([0-9]{4})')
        tile_pattern = re.compile(expression, re.IGNORECASE)
    match_label = 'tile sets' if tile_pattern else 'files'

    for candidate in candidates:
        if tile_pattern is None and candidate.is_file():
            result = (candidate, None)
            break
    else:
        for candidate in candidates:
            if not candidate.parent.is_dir():
                continue
            matches = texture_matches(candidate.parent.iterdir(), candidate.name, tile_pattern)
            if len(matches) == 1:
                result = (next(iter(matches)), None)
                _texture_paths[key] = result
                return result
            if len(matches) > 1:
                result = (None, f'Ambiguous texture {texname!r}: {len(matches)} matching {match_label}')
                _texture_paths[key] = result
                return result
        if search and directory not in _texture_trees:
            index = {}
            for folder, _, names in os.walk(directory):
                for name in names:
                    index.setdefault(name.casefold(), []).append(Path(folder) / name)
            _texture_trees[directory] = index
        matches = set()
        if search:
            index = _texture_trees[directory]
            if tile_pattern is None:
                matches = set(index.get(texpath.name.casefold(), ()))
            else:
                tiles = (path for name, paths in index.items() if tile_pattern.fullmatch(name) for path in paths)
                matches = texture_matches(tiles, texpath.name, tile_pattern)
        if len(matches) == 1:
            result = (next(iter(matches)), None)
        elif matches:
            result = (None, f'Ambiguous texture {texname!r}: {len(matches)} matching {match_label}')
        else:
            result = (None, f'Texture not found: {texname!r}')
    _texture_paths[key] = result
    return result


def load_material_image(filename, search, texname, notes):
    if isinstance(texname, BitmapTexture):
        notes.extend(f'{texname.path!r}: {note}' for note in texname.notes)
        texname = texname.path
    if not isinstance(texname, str) or not texname:
        return None
    try:
        path, note = find_texture(filename, texname, search)
        if path is not None:
            image = bpy.data.images.load(str(path), check_existing=True)
            if '<UDIM>' in path.name and image.source != 'TILED':
                image.source = 'TILED'
                image.reload()
                # Blender initializes a token path using tile 1001. If it is
                # absent, get the input colorspace from the first saved tile.
                first_tile = min((tile.number for tile in image.tiles), default=1001)
                if first_tile != 1001:
                    first_path = path.with_name(path.name.replace('<UDIM>', str(first_tile)))
                    sample = bpy.data.images.load(str(first_path), check_existing=False)
                    try:
                        image.colorspace_settings.name = sample.colorspace_settings.name
                    finally:
                        bpy.data.images.remove(sample)
            return image
    except (OSError, ValueError, RuntimeError) as exc:
        note = f'Cannot open texture {texname!r}: {exc}'
    notes.append(note)
    return None


def uv_map_name(channel):
    return "UVMap" if channel == 1 else f"UVMap_{channel}"


def apply_bitmap_placement(texture, source):
    if not isinstance(source, BitmapTexture):
        return
    target = texture.node_image
    if source.scale is not None:
        target = texture.node_mapping
        target.vector_type = 'POINT'
        texture.scale = (*source.scale, 1.0)
    if source.channel != 1:
        # Named attributes also read the corner vector used for UV sets beyond Blender's UV-layer limit.
        name = uv_map_name(source.channel)
        tree = target.id_data
        node = next((n for n in tree.nodes if n.type == 'ATTRIBUTE' and n.attribute_name == name), None)
        if node is None:
            node = tree.nodes.new('ShaderNodeAttribute')
            node.attribute_name = name
            node.location = (target.location.x - node.width - 60, target.location.y)
        tree.links.new(node.outputs['Vector'], target.inputs['Vector'])


def image_for_texture(image, texture):
    # Blender's texture wrapper may change an unused Image's colorspace in
    # place. Keep the file colorspace if another slot later uses it as color.
    colorspace = image.colorspace_settings
    name = texture.colorspace_name
    is_data = texture.colorspace_is_data
    if (name is ... or name == colorspace.name) and (is_data is ... or is_data == colorspace.is_data):
        return image
    key = image, name, is_data
    variant = _texture_image_variants.get(key)
    if variant is None:
        variant = image.copy()
        if is_data is not ...:
            variant.colorspace_settings.is_data = is_data
        if name is not ...:
            variant.colorspace_settings.name = name
        _texture_image_variants[key] = variant
    return variant


def apply_material(shader, values, filename, search, notes):
    material = shader.material
    shader.base_color = material.diffuse_color[:3] = values.get('diffuse', (0.8, 0.8, 0.8))
    shader.specular_tint = material.specular_color[:3] = values.get('specular', (1.0, 1.0, 1.0))
    shader.specular = material.specular_intensity = values.get('glossines', 0.5)
    shader.roughness = material.roughness = values.get('roughness', 1.0 - values.get('shinines', 0.6))
    shader.alpha = material.diffuse_color[3] = values.get('opacity', 1.0)
    shader.metallic = material.metallic = values.get('metallic', 0.0)
    shader.emission_color = values.get('emissive', (0.0, 0.0, 0.0))
    emission_strength = values.get('emission_strength')
    if emission_strength is not None:
        shader.emission_strength = emission_strength
    shader.ior = values.get('refraction', 1.45)
    shader.transmission = values.get('transmission', 0.0)

    texture_slots = (
        ('bitmap', 'base_color_texture'), ('shinmap', 'roughness_texture'),
        ('glossmap', 'specular_tint_texture'), ('metalmap', 'metallic_texture'),
        ('normalmap', 'normalmap_texture'), ('emission_map', 'emission_color_texture'),
        ('emission_strength_map', 'emission_strength_texture'), ('transmission_map', 'transmission_texture'),
    )
    images = {}
    for key, output in texture_slots:
        source = values.get(key)
        image = load_material_image(filename, search, source, notes)
        if image is not None:
            if key == 'normalmap':
                shader.normalmap_strength = values.get('strength', 0.8)
            texture = getattr(shader, output)
            texture.image = image_for_texture(image, texture)
            apply_bitmap_placement(texture, source)
            if key == 'normalmap' and isinstance(source, BitmapTexture) and source.channel != 1:
                shader.node_normalmap.uv_map = uv_map_name(source.channel)
            images[key] = image

    opacity_source = values.get('transmap')
    alpha = load_material_image(filename, search, opacity_source, notes)
    if alpha is not None:
        embedded_alpha = alpha == images.get('bitmap') and alpha.channels in {2, 4} and alpha.depth not in {8, 24}
        color_source = values.get('bitmap')
        same_placement = (getattr(opacity_source, 'scale', None) == getattr(color_source, 'scale', None)
                          and getattr(opacity_source, 'channel', 1) == getattr(color_source, 'channel', 1))
        if embedded_alpha and same_placement:
            output = shader.base_color_texture.node_image.outputs['Alpha']
        else:
            alpha_texture = shader.alpha_texture
            alpha_texture.image = image_for_texture(alpha, alpha_texture)
            apply_bitmap_placement(alpha_texture, opacity_source)
            output = alpha_texture.node_image.outputs['Alpha' if embedded_alpha else 'Color']
        material.node_tree.links.new(output, shader.node_principled_bsdf.inputs['Alpha'])
    if alpha is not None or shader.alpha < 1.0:
        if hasattr(material, 'surface_render_method'):
            material.surface_render_method = 'DITHERED'
        elif hasattr(material, 'blend_method'):
            material.blend_method = 'HASHED'


def create_imported_material(filename, search, mat):
    if mat in _imported_materials:
        return _imported_materials[mat]

    source_type = get_cls_name(mat)
    notes = []
    try:
        values, name = parse_material(mat)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, struct.error) as exc:
        values, name = None, source_type
        notes.append(f'Cannot read material {source_type}: {exc}')
    if values is not None:
        notes.extend(values.get('notes', []))
        texname = values.get('bitmap')
        if isinstance(texname, BitmapTexture):
            texname = texname.path
        if isinstance(texname, str):
            texture_stem = Path(texname.replace('\\', '/')).stem
            name = f'{name}_{texture_stem}'
    material = bpy.data.materials.new(str(name))
    material['max_material_class'] = source_type
    if values is None:
        notes.append(f'Placeholder for material {source_type}')
    else:
        try:
            apply_material(PrincipledBSDFWrapper(material, is_readonly=False), values, filename, search, notes)
        except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
            notes.append(f'Partial conversion for material {source_type}: {exc}')
    if notes:
        material['max_import_note'] = '\n'.join(dict.fromkeys(notes))
    _imported_materials[mat] = material
    return material


def material_slot_references(mat):
    # Indexed records can leave gaps, while ordered records carry implicit slots.
    refs = get_reference(mat) or dict(enumerate(get_references(mat)))
    return {index: ref for index, ref in refs.items()
            if ref is None or get_super_id(ref) in {0, 0x0C00}}


def multimaterial_slot_references(mat):
    refs = get_reference(mat) or dict(enumerate(get_references(mat)))
    parameters = refs.get(0)
    if get_guid(parameters) != 0x82:  # ParamBlock2
        return material_slot_references(mat)

    # ParamBlock2 occupies reference 0. Parameter 3 pairs zero-based mesh
    # material IDs with sub-material references 1, 2, ...
    slots = {index - 1: ref for index, ref in refs.items()
             if index > 0 and (ref is None or get_super_id(ref) in {0, 0x0C00})}
    for parameter in parameters.children:
        data = parameter.data
        if parameter.types not in {0x000E, 0x100E} or not isinstance(data, bytes):
            continue
        if len(data) < 19 or data[:15] != bytes.fromhex('03 00 01 08 00 00 00 10 80 00 00 00 00 00 00'):
            continue
        count = get_long(data, 15)[0]
        if len(data) != 19 + 5 * count or any(tag != 0x40 for tag in data[19::5]):
            continue
        ids = [get_long(data, offset)[0] for offset in range(20, len(data), 5)]
        if any(material_id > 0xFFFF for material_id in ids):
            continue
        resolved = {}
        for index, material_id in enumerate(ids):
            resolved.setdefault(material_id, slots.get(index))
        return resolved
    return slots


def add_material_slots(filename, search, materials, mat, notes, active):
    if mat is None or mat in active:
        return {}
    uid = get_guid(mat)
    if uid not in {0x0200, LAYER_MTL, SHEL_MTL, VTWO_MTL}:
        index = len(materials)
        materials.append(create_imported_material(filename, search, mat))
        return {0: index}

    if uid == LAYER_MTL:
        refs = get_references(mat)
        slots = material_slot_references(refs[0]) if refs and refs[0] else {}
    elif uid == 0x0200:
        slots = multimaterial_slot_references(mat)
    else:
        slots = material_slot_references(mat)
    if uid != 0x0200:
        notes.append(f'Imported sub-materials of {get_cls_name(mat)} without their blending settings')

    result = {}
    if slots:
        active.add(mat)
        try:
            for material_id, submaterial in slots.items():
                entries = add_material_slots(filename, search, materials, submaterial, notes, active)
                if entries:
                    result[material_id] = next(iter(entries.values()))
        finally:
            active.remove(mat)
    if not result:
        index = len(materials)
        materials.append(create_imported_material(filename, search, mat))
        result[0] = index
    return result


def adjust_material(filename, search, obj, mat, *, face_ids=()):
    if obj is None or mat is None:
        return {}

    notes = []
    materials = obj.data.materials
    result = add_material_slots(filename, search, materials, mat, notes, set())
    if get_guid(mat) == 0x0200:
        unresolved = sorted(set(face_ids).difference(result))
        if unresolved:
            placeholder = bpy.data.materials.new(f'{get_cls_name(mat)} - missing sub-material')
            slot = len(materials)
            materials.append(placeholder)
            result.update(dict.fromkeys(unresolved, slot))
            notes.append(f'No sub-material reference for face IDs: {", ".join(map(str, unresolved))}')
    if notes:
        current = obj.get('max_import_note')
        if current:
            notes.insert(0, current)
        obj['max_import_note'] = '\n'.join(dict.fromkeys(notes))
    return result


def get_bezier_floats(pos):
    refs = get_references(pos)
    floats = get_point_3d(pos)
    if any(rf.get_first(0x2501) for rf in refs):
        floats.clear()
        for ref in refs:
            floats.append(ref.get_first(0x2501).data[0])
    return floats


def get_position(pos):
    position = mathutils.Vector()
    if (pos):
        uid = get_guid(pos)
        if (uid == MATRIX_POS):  # Position XYZ
            position = mathutils.Vector(get_bezier_floats(pos))
        elif (uid == 0x2008):  # Bezier Position
            position = mathutils.Vector(pos.get_first(0x2503).data)
        elif (uid == 0x442312):  # TCB Position
            position = mathutils.Vector(pos.get_first(0x2503).data)
        elif (uid == 0x4B4B1002):  # Position List
            refs = get_references(pos)
            if (len(refs) >= 3):
                return get_position(refs[0])
    return position


def get_rotation(pos):
    rotation = mathutils.Quaternion()
    if (pos):
        uid = get_guid(pos)
        if (uid == 0x2012):  # Euler XYZ
            rot = get_bezier_floats(pos)
            rotation = mathutils.Euler((rot[0], rot[1], rot[2])).to_quaternion()
        elif (uid == 0x442313):  # TCB Rotation
            rot = pos.get_first(0x2504).data
            rotation = mathutils.Quaternion((rot[3], rot[2], rot[1], rot[0]))
        elif (uid == MATRIX_ROT):  # Rotation Wire
            return get_rotation(get_references(pos)[0])
        elif (uid == 0x4B4B1003):  # Rotation List
            refs = get_references(pos)
            if (len(refs) > 3):
                return get_rotation(refs[0])
    return rotation


def get_scale(pos):
    scale = mathutils.Vector((1.0, 1.0, 1.0))
    if (pos):
        uid = get_guid(pos)
        if (uid == MATRIX_SCL):  # ScaleXYZ
            pos = get_bezier_floats(pos)
        elif (uid == 0x2010):  # Bezier Scale
            scl = pos.get_first(0x2501)
            if (scl is None):
                scl = pos.get_first(0x2505)
            pos = scl.data
        elif (uid == 0x442315):  # TCB Zoom
            scl = pos.get_first(0x2501)
            if (scl is None):
                scl = pos.get_first(0x2505)
            pos = scl.data
        elif (uid == 0x4B4B1002):  # Scale List
            refs = get_references(pos)
            if (len(refs) >= 3):
                return get_scale(refs[0])
        else:
            pos = (1.0, 1.0, 1.0)
        scale = mathutils.Vector(pos[:3])
    return scale


def create_matrix(prc):
    uid = get_guid(prc)
    mtx = mathutils.Matrix.Identity(4)
    if (uid == 0x2005):  # Position/Rotation/Scale
        pos = get_position(get_references(prc)[0])
        rot = get_rotation(get_references(prc)[1])
        scl = get_scale(get_references(prc)[2])
        mtx = mathutils.Matrix.LocRotScale(pos, rot, scl)
    return mtx


def get_matrix_mesh_material(node):
    refs = get_reference(node)
    if (refs):
        prs = refs.get(0, None)
        msh = refs.get(1, None)
        mat = refs.get(3, None)
        lyr = refs.get(6, None)
    else:
        refs = get_references(node)
        prs = refs[0] if len(refs) else None
        msh = refs[1] if len(refs) > 1 else None
        mat = refs[3] if len(refs) > 3 else None
        lyr = refs[6] if len(refs) > 6 else None
    return prs, msh, mat, lyr


def adjust_matrix(obj, node):
    mtx = create_matrix(node)
    obj.matrix_world = mtx @ obj.matrix_world.copy()
    return mtx


def draw_shape(name, mesh):
    vertices = list(zip(mesh.verts[::3], mesh.verts[1::3], mesh.verts[2::3]))
    invalid_vertices = {i for i, vertex in enumerate(vertices) if not all(map(math.isfinite, vertex))}
    for index in invalid_vertices:
        vertices[index] = (0.0, 0.0, 0.0)
    if invalid_vertices:
        mesh.notes.append(f"Replaced {len(invalid_vertices)} non-finite vertex coordinates")

    seen = set()
    source_indices = []
    faces = []
    for index, face in enumerate(mesh.faces):
        key = frozenset(face)
        if (len(face) < 3 or len(key) != len(face) or key in seen
                or any(v < 0 or v >= len(vertices) or v in invalid_vertices for v in face)):
            continue
        seen.add(key)
        source_indices.append(index)
        faces.append(face)
    if len(faces) != len(mesh.faces):
        mesh.notes.append(f"Skipped {len(mesh.faces) - len(faces)} invalid or duplicate faces")

    loose_edges = []
    if mesh.edge_records is not None:
        edges = {tuple(sorted((a, b))) for face in faces for a, b in zip(face, (*face[1:], face[0]))}
        for flags, a, b in struct.iter_unpack("<III", mesh.edge_records):
            if flags & 2 or a == b or max(a, b) >= len(vertices) or a in invalid_vertices or b in invalid_vertices:
                continue
            edge = (min(a, b), max(a, b))
            if edge not in edges:
                loose_edges.append(edge)
                edges.add(edge)

    shape = bpy.data.meshes.new(name)
    shape.from_pydata(vertices, loose_edges, faces)
    return shape, source_indices


def draw_map(shape, mesh, channel, source_indices):
    if channel < -2:
        mesh.notes.append(f"Unsupported hidden map channel {channel}")
        return
    coordinates, faces = mesh.maps[channel]
    vertex_count = len(coordinates) // 3
    if len(faces) != len(mesh.faces) or len(coordinates) % 3:
        mesh.notes.append(f"Map channel {channel} does not match the mesh topology")
        return
    values = []
    w_values = []
    for face_index in source_indices:
        indices = faces[face_index]
        if len(indices) != len(mesh.faces[face_index]) or any(i < 0 or i >= vertex_count for i in indices):
            mesh.notes.append(f"Map channel {channel} has invalid face corners")
            return
        for index in indices:
            u, v, w = coordinates[index * 3:index * 3 + 3]
            if channel == -2:  # MAP_ALPHA stores a scalar in the first color component.
                values.append(u)
            elif channel <= 0:
                values.extend((u, v, w, 1.0))
            else:
                values.extend((u, v))
                w_values.append(w)
    if not values:
        return
    if not all(map(math.isfinite, values)):
        mesh.notes.append(f"Map channel {channel} has non-finite coordinates")
        return
    if channel == -2:
        layer = shape.attributes.new(name="max_vertex_alpha", type='FLOAT', domain='CORNER')
        layer.data.foreach_set("value", values)
    elif channel <= 0:
        if channel == 0:
            alpha = shape.attributes.get("max_vertex_alpha")
            if alpha is not None:
                components = array.array('f', [0]) * len(alpha.data)
                alpha.data.foreach_get("value", components)
                values[3::4] = components
        name = "Color" if channel == 0 else "Illumination"
        layer = shape.color_attributes.new(name=name, type='FLOAT_COLOR', domain='CORNER')
        layer.data.foreach_set("color", values)
        if channel == 0:
            shape.color_attributes.active_color = layer
            shape.color_attributes.render_color_index = shape.color_attributes.find(name)
    else:
        name = uv_map_name(channel)
        if not all(map(math.isfinite, w_values)):
            mesh.notes.append(f"Map channel {channel} has non-finite W coordinates; replaced those values with zero")
            w_values = [w if math.isfinite(w) else 0.0 for w in w_values]
        layer = shape.uv_layers.new(name=name, do_init=False)
        if layer is None:  # Blender limits the number of native UV maps.
            layer = shape.attributes.new(name=name, type='FLOAT_VECTOR', domain='CORNER')
            vectors = [0.0] * (3 * len(w_values))
            vectors[::3], vectors[1::3], vectors[2::3] = values[::2], values[1::2], w_values
            layer.data.foreach_set("vector", vectors)
            mesh.notes.append(f"Map channel {channel} stored as a corner vector attribute (UV layer limit)")
        else:
            layer.uv.foreach_set("vector", values)
            if any(w_values):
                w_layer = shape.attributes.new(name=name + "_W", type='FLOAT', domain='CORNER')
                w_layer.data.foreach_set("value", w_values)


def draw_smoothing(shape, masks):
    # Blender face integer attributes are signed; the stored bits remain the Max mask.
    signed_masks = [mask if mask < 0x80000000 else mask - 0x100000000 for mask in masks]
    attribute = shape.attributes.new(name="max_smoothing_group", type='INT', domain='FACE')
    attribute.data.foreach_set("value", signed_masks)
    shape.polygons.foreach_set("use_smooth", [bool(mask) for mask in masks])
    edge_users = [0] * len(shape.edges)
    edge_masks = [0xFFFFFFFF] * len(shape.edges)
    for polygon, mask in zip(shape.polygons, masks):
        for loop_index in polygon.loop_indices:
            edge_index = shape.loops[loop_index].edge_index
            edge_users[edge_index] += 1
            edge_masks[edge_index] &= mask
    sharp = [count > 1 and not mask for count, mask in zip(edge_users, edge_masks)]
    if any(sharp):
        shape.edges.foreach_set("use_edge_sharp", sharp)


def create_shape(context, settings, node, mesh, mat):
    filename, obtypes, search = settings
    name = get_node_name(node)
    shape, source_indices = draw_shape(name, mesh)
    if len(source_indices) != len(mesh.faces):
        # Keep source face numbers until saved per-corner normals have been applied.
        shape["_max_import_face_map"] = [len(mesh.faces), *source_indices]
    for channel in sorted(mesh.maps):
        if channel <= 0 or 'UV' in obtypes:
            draw_map(shape, mesh, channel, source_indices)
    if mesh.smoothing and source_indices:
        draw_smoothing(shape, [mesh.smoothing[index] for index in source_indices])

    obj = bpy.data.objects.new(name, shape)
    context.view_layer.active_layer_collection.collection.objects.link(obj)
    material_ids = [mesh.mats[index] for index in source_indices] if mesh.mats else []
    if material_ids:
        attribute = shape.attributes.new(name="max_material_id", type='INT', domain='FACE')
        attribute.data.foreach_set("value", material_ids)
    if 'MATERIAL' in obtypes:
        slots = adjust_material(filename, search, obj, mat, face_ids=material_ids)
        if material_ids and slots:
            shape.polygons.foreach_set("material_index", [slots.get(mid, 0) for mid in material_ids])
    if mesh.notes:
        obj["max_import_note"] = "\n".join(filter(None, [obj.get("max_import_note"), *mesh.notes]))
    shape.update()
    return [obj]


def create_dummy_object(context, node, point_source=None):
    dummy = bpy.data.objects.new(get_node_name(node), None)
    dummy.empty_display_type = 'PLAIN_AXES'
    if point_source is not None:
        parameters = get_primitive_parameters(point_source)
        size = get_primitive_float(parameters, 0)
        if size > 0:
            dummy.empty_display_size = size
    context.view_layer.active_layer_collection.collection.objects.link(dummy)
    return dummy


def create_editable_poly(context, settings, node, msh, mat):
    polychunk = msh.get_first(0x08FE)
    if polychunk is None:
        return []
    mesh = Mesh3d()
    vertex_chunk = polychunk.get_first(0x0100)
    if vertex_chunk is None:
        return []
    mesh.verts = calc_point(vertex_chunk.data)
    edge_chunk = polychunk.get_first(0x010A)
    if edge_chunk is not None:
        data = edge_chunk.data
        if isinstance(data, bytes) and len(data) >= 4 and len(data) == 4 + i32(data) * 12:
            # MNMesh serializes count, then (flags, vertex A, vertex B) for each edge.
            mesh.edge_records = memoryview(data)[4:]
        else:
            mesh.notes.append("Unrecognized Editable Poly edge layout; used the polygon boundaries")

    face_chunk = polychunk.get_first(0x011A)
    if face_chunk is not None:
        mesh.faces, mesh.mats, mesh.smoothing = get_poly_faces(face_chunk)
    if not mesh.faces:
        for child in polychunk.children:
            if child.types == 0x0118:
                face, material = get_face_chunks(child)
                mesh.faces.append(face)
                mesh.mats.append(material)
    if not mesh.faces:
        legacy_faces = polychunk.get_first(0x0108)
        if legacy_faces is not None:
            mesh.faces, mesh.mats = get_poly_loops(legacy_faces)
        else:
            indexed_faces = polychunk.get_first(0x0310)
            if indexed_faces is not None:
                mesh.faces = get_poly_data(indexed_faces)
    read_mesh_maps(mesh, polychunk.children, {0x0124}, 0x0128, 0x012B,
                   calc_point_float, get_poly_data)
    return create_shape(context, settings, node, mesh, mat)


def create_editable_mesh(context, settings, node, msh, mat):
    meshchunk = msh.get_first(0x08FE)
    if meshchunk is None:
        return []
    vertex_chunk = meshchunk.get_first(0x0914)
    face_chunk = meshchunk.get_first(0x0912)
    if vertex_chunk is None or face_chunk is None:
        return []
    mesh = Mesh3d()
    mesh.verts = get_point_array(vertex_chunk.data)
    mesh.faces, mesh.mats, mesh.smoothing = get_mesh_polys(face_chunk.data)
    channel_types = {0x0924, 0x0959}
    read_mesh_maps(mesh, meshchunk.children, channel_types, 0x0916, 0x0918,
                   get_point_array, get_uvw_coords, default_channel=1)
    read_mesh_maps(mesh, meshchunk.children, channel_types, 0x2394, 0x2396,
                   get_point_array, get_uvw_coords)
    return create_shape(context, settings, node, mesh, mat)


def stored_mesh_layout(source):
    """Recognize standard mesh serialization directly on another geometry class."""
    if get_super_id(source) != 0x10 or get_guid(source) == BONE:
        return None
    geometry = source.get_first(0x08FE)
    if not getattr(geometry, 'children', None):
        return None

    def counted_records(kind, stride, minimum):
        chunk = geometry.get_first(kind)
        data = chunk.data if chunk is not None else None
        if not isinstance(data, bytes) or len(data) < 4:
            return False
        count = i32(data)
        return count >= minimum and len(data) == 4 + count * stride

    if counted_records(0x0914, 12, 3) and counted_records(0x0912, 20, 1):
        return 'TRI'
    if not counted_records(0x0100, 16, 3):
        return None
    faces = geometry.get_first(0x011A)
    if faces is not None and isinstance(faces.data, bytes) and len(faces.data) >= 22:
        count, degree = struct.unpack_from('<II', faces.data)
        if 0 < count <= (len(faces.data) - 4) // 18 and 3 <= degree <= (len(faces.data) - 10) // 4:
            return 'POLY'
    if counted_records(0x0108, 24, 1):
        return 'POLY'
    for chunk in geometry.children:
        if chunk.types == 0x0118 and getattr(chunk, 'children', None):
            indices = chunk.get_first(0x0110)
            if indices is not None and isinstance(indices.data, bytes) and len(indices.data) >= 16:
                if len(indices.data) == 4 + i32(indices.data) * 4:
                    return 'POLY'
        if chunk.types == 0x0310 and isinstance(chunk.data, bytes) and len(chunk.data) >= 16:
            if 3 <= i32(chunk.data) <= (len(chunk.data) - 4) // 4:
                return 'POLY'
    return None


def get_primitive_parameters(primitive):
    references = get_references(primitive)
    block = references[0] if references else get_reference(primitive).get(0)
    if block is None:
        return {}
    parameters = {}
    for child in block.children:
        if isinstance(child.data, bytes) and (child.types, len(child.data)) in {(0x000A, 15), (0x000E, 19)}:
            # Legacy PB2 records retain the explicit parameter ID and store the scalar at the end.
            parameters[i16(child.data)] = child.data[-4:]
        elif child.types == 0x100E and len(child.data) >= 11:
            parameters[i16(child.data)] = child.data[-4:]
        elif child.types == 0x0002:
            index = child.get_first(0x0003)
            value = child.get_first(0x0100) or child.get_first(0x0101)
            if index is not None and value is not None and len(value.data) == 4:
                parameters[i32(index.data)] = value.data
    if not parameters:
        for index, child in enumerate(block.children[1:]):
            if isinstance(child.data, bytes) and len(child.data) == PACKED_PRIMITIVE_PARAMETER_SIZE:
                parameters[index] = child.data[-4:]
    return parameters


def get_primitive_float(parameters, index, default=0.0):
    data = parameters.get(index)
    value = get_float(data)[0] if data is not None else default
    if not math.isfinite(value):
        raise ValueError(f"Non-finite primitive parameter {index}")
    return value


def get_primitive_segments(parameters, index, default, minimum=1):
    data = parameters.get(index)
    value = struct.unpack("<i", data)[0] if data is not None else default
    return value if minimum <= value <= 1024 else default


def finish_primitive(context, settings, node, mat, note=None):
    filename, obtypes, search = settings
    obj = context.object
    obj.name = get_node_name(node)
    if 'UV' not in obtypes:
        for layer in list(obj.data.uv_layers):
            obj.data.uv_layers.remove(layer)
    if 'MATERIAL' in obtypes:
        adjust_material(filename, search, obj, mat)
    if note:
        obj["max_import_note"] = "\n".join(filter(None, [obj.get("max_import_note"), note]))
    return [obj]


def create_plane(context, settings, node, plane, mat, mtx):
    parameters = get_primitive_parameters(plane)
    if not {0, 1} <= parameters.keys():
        return []
    length = get_primitive_float(parameters, 0)
    width = get_primitive_float(parameters, 1)
    length_segments = get_primitive_segments(parameters, 2, 1)
    width_segments = get_primitive_segments(parameters, 3, 1)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=width_segments,
                                   y_subdivisions=length_segments,
                                   size=1.0, calc_uvs='UV' in settings[1])
    context.object.data.transform(mathutils.Matrix.Diagonal((width, length, 1.0, 1.0)))
    return finish_primitive(context, settings, node, mat)


def create_box(context, settings, node, box, mat, mtx):
    parameters = get_primitive_parameters(box)
    if not {0, 1, 2} <= parameters.keys():
        return []
    length, width, height = (get_primitive_float(parameters, index) for index in range(3))
    segments = [get_primitive_segments(parameters, index, 1) for index in range(3, 6)]
    mesh = Mesh3d()
    vertices = {}
    uv_coords, uv_faces = [], []
    use_uvs = 'UV' in settings[1]
    # fixed axis, side, U axis, V axis, material ID, and winding.
    sides = ((2, 0, 0, 1, 1, False), (2, 1, 0, 1, 0, True),
             (1, 0, 0, 2, 4, True), (0, 1, 1, 2, 3, True),
             (1, 1, 0, 2, 5, False), (0, 0, 1, 2, 2, False))
    for side_index, (axis, side, u_axis, v_axis, material, forward) in enumerate(sides):
        u_count, v_count = segments[u_axis], segments[v_axis]
        for v in range(v_count):
            for u in range(u_count):
                face, uv_face = [], []
                corners = ((u, v), (u + 1, v), (u + 1, v + 1), (u, v + 1))
                if forward == (height < 0):
                    corners = corners[::-1]
                for corner_u, corner_v in corners:
                    grid = [0, 0, 0]
                    grid[axis] = side * segments[axis]
                    grid[u_axis], grid[v_axis] = corner_u, corner_v
                    key = tuple(grid)
                    index = vertices.get(key)
                    if index is None:
                        index = vertices[key] = len(vertices)
                        mesh.verts.extend((abs(width) * (grid[0] / segments[0] - 0.5),
                                           abs(length) * (grid[1] / segments[1] - 0.5),
                                           height * grid[2] / segments[2]))
                    face.append(index)
                    if use_uvs:
                        texture_u = corner_u / u_count
                        if not forward:
                            texture_u = 1.0 - texture_u
                        uv_face.append(len(uv_coords) // 3)
                        uv_coords.extend((texture_u, corner_v / v_count, 0.0))
                mesh.faces.append(face)
                mesh.mats.append(material)
                mesh.smoothing.append(1 << (side_index + 1))
                if use_uvs:
                    uv_faces.append(uv_face)
    if use_uvs:
        mesh.maps[1] = uv_coords, uv_faces
    return create_shape(context, settings, node, mesh, mat)


def create_sphere(context, settings, node, sphere, mat, mtx):
    parameters = get_primitive_parameters(sphere)
    if 0 not in parameters:
        return []
    radius = abs(get_primitive_float(parameters, 0))
    segments = get_primitive_segments(parameters, 1, 32, minimum=4)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=radius, segments=segments, ring_count=segments // 2)
    if parameters.get(5, b"\0" * 4) != b"\0" * 4:
        context.object.data.transform(mathutils.Matrix.Translation((0.0, 0.0, radius)))
    hemisphere = get_primitive_float(parameters, 3)
    note = "Sphere hemisphere was rebuilt as a full sphere" if hemisphere else None
    return finish_primitive(context, settings, node, mat, note)


def create_torus(context, settings, node, torus, mat, mtx):
    parameters = get_primitive_parameters(torus)
    if not {0, 1} <= parameters.keys():
        return []
    major_radius = abs(get_primitive_float(parameters, 0))
    minor_radius = abs(get_primitive_float(parameters, 1))
    major_segments = get_primitive_segments(parameters, 4, 48, minimum=3)
    minor_segments = get_primitive_segments(parameters, 5, 12, minimum=3)
    bpy.ops.mesh.primitive_torus_add(major_radius=major_radius, minor_radius=minor_radius,
                                    major_segments=major_segments, minor_segments=minor_segments)
    return finish_primitive(context, settings, node, mat)


def create_cylinder(context, settings, node, cylinder, mat, mtx):
    parameters = get_primitive_parameters(cylinder)
    if not {0, 1} <= parameters.keys():
        return []
    radius = abs(get_primitive_float(parameters, 0))
    height = get_primitive_float(parameters, 1)
    sides = get_primitive_segments(parameters, 4, 32, minimum=3)
    bpy.ops.mesh.primitive_cylinder_add(vertices=sides, radius=radius, depth=abs(height))
    context.object.data.transform(mathutils.Matrix.Translation((0.0, 0.0, height / 2.0)))
    height_segments = get_primitive_segments(parameters, 2, 1)
    cap_segments = get_primitive_segments(parameters, 3, 1)
    note = None
    if height_segments > 1 or cap_segments > 1:
        note = "Cylinder height and cap subdivisions were not retained"
    return finish_primitive(context, settings, node, mat, note)


def create_cone(context, settings, node, cone, mat, mtx):
    parameters = get_primitive_parameters(cone)
    if not {0, 1, 2} <= parameters.keys():
        return []
    radius1, radius2, height = (get_primitive_float(parameters, index) for index in range(3))
    bottom, top = (radius1, radius2) if height >= 0 else (radius2, radius1)
    bpy.ops.mesh.primitive_cone_add(radius1=abs(bottom), radius2=abs(top), depth=abs(height))
    context.object.data.transform(mathutils.Matrix.Translation((0.0, 0.0, height / 2.0)))
    return finish_primitive(context, settings, node, mat)


def create_mesh(context, settings, node, msh, mat, mtx):
    from .extra_primitives import CAPSULE, TUBE, create_capsule, create_tube
    from .geosphere import GEOSPHERE, create_geosphere

    created = []
    uid = get_guid(msh)
    if msh is not None:
        if (uid in {POLY_MESH, EDIT_POLY}):
            created = create_editable_poly(context, settings, node, msh, mat)
        elif msh.get_first(0x08FE) and (uid in {0x10, 0x11, 0x12, 0x16, 0x19, EDIT_MESH}):
            created = create_editable_mesh(context, settings, node, msh, mat)
        elif (uid in {0x10, 0x14, 0x19} and 'PRIMITIVE' in settings[1]):
            created = create_box(context, settings, node, msh, mat, mtx)
        elif (uid == 0x011 and 'PRIMITIVE' in settings[1]):
            created = create_sphere(context, settings, node, msh, mat, mtx)
        elif uid == GEOSPHERE and 'PRIMITIVE' in settings[1]:
            created = create_geosphere(context, settings, node, msh, mat)
        elif (uid == 0x012 and 'PRIMITIVE' in settings[1]):
            created = create_cylinder(context, settings, node, msh, mat, mtx)
        elif (uid == 0x020 and 'PRIMITIVE' in settings[1]):
            created = create_torus(context, settings, node, msh, mat, mtx)
        elif (uid == CONE and 'PRIMITIVE' in settings[1]):
            created = create_cone(context, settings, node, msh, mat, mtx)
        elif (uid == PLANE and 'PRIMITIVE' in settings[1]):
            created = create_plane(context, settings, node, msh, mat, mtx)
        elif uid == CAPSULE and 'PRIMITIVE' in settings[1]:
            created = create_capsule(context, settings, node, msh, mat)
        elif uid == TUBE and 'PRIMITIVE' in settings[1]:
            created = create_tube(context, settings, node, msh, mat)
        elif uid in {DUMMY, POINT} and 'EMPTY' in settings[1]:
            created = [create_dummy_object(context, node, msh if uid == POINT else None)]
    return created, uid


def saved_base_object(msh):
    """Follow the stored base of a derived object without executing modifiers."""
    seen = set()
    while get_guid(msh) in {0x2032, 0x2033}:
        if msh in seen:
            return None
        seen.add(msh)
        refs = get_references(msh)
        msh = refs[-1] if refs else None
    return msh


def object_offset(node):
    location = node.get_first(0x096A)
    rotation = node.get_first(0x096B)
    scale = node.get_first(0x096C)
    location = mathutils.Vector(location.data[:3]) if location else mathutils.Vector()
    # Stored Max quaternions make row-vector matrices; Blender uses column vectors.
    # See Ryzom's pipeline_max_export_common/max_math.cpp, quatToMatrix3 and composePRS.
    def rotation_matrix(values):
        x, y, z, w = values
        return mathutils.Quaternion((w, -x, -y, -z)).normalized().to_matrix().to_4x4()

    rotate = rotation_matrix(rotation.data[:4]) if rotation else mathutils.Matrix.Identity(4)
    dimensions = scale.data[:3] if scale else (1.0, 1.0, 1.0)
    stretch = mathutils.Matrix.Diagonal((*dimensions, 1.0))
    if scale and len(scale.data) >= 7:
        axes = rotation_matrix(scale.data[3:7])
        stretch = axes @ stretch @ axes.inverted()
    return mathutils.Matrix.Translation(location) @ stretch @ rotate


def create_object(context, settings, node, msh, mat, transform, instances, report, group=False):
    from .mesh_normals import apply_saved_normals
    from .scene_objects import create_scene_object

    source = saved_base_object(msh)
    obj_type = get_guid(source)
    offset = mathutils.Matrix.Identity(4)
    if transform:
        try:
            offset = object_offset(node)
        except (AttributeError, TypeError, ValueError) as exc:
            report(node, f"Object offset could not be read; used the default offset: {exc}")
    geometry_key = None
    editable = obj_type in {EDIT_MESH, EDIT_POLY, POLY_MESH}
    layout = None if editable else stored_mesh_layout(source)
    if editable or layout:
        geometry_key = (msh, mat, tuple(value for row in offset for value in row))
        if geometry_key in instances:
            mesh, note = instances[geometry_key]
            obj = bpy.data.objects.new(get_node_name(node), mesh)
            if note:
                obj['max_import_note'] = note
            context.view_layer.active_layer_collection.collection.objects.link(obj)
            if source is not msh:
                report(node, "Imported the saved base mesh. Modifier results may differ.")
            return [obj]

    stored_poly = False
    if msh is None and group and 'EMPTY' in settings[1]:
        created = [create_dummy_object(context, node)]
    else:
        created, _ = create_mesh(context, settings, node, source, mat, None)
        if not created:
            created = create_scene_object(context, node, source) or []
        if not created and layout:
            stored_poly = layout == 'POLY'
            reader = create_editable_poly if stored_poly else create_editable_mesh
            created = reader(context, settings, node, source, mat)
            for obj in created:
                note = f"Read the standard saved mesh from {get_cls_name(source)}."
                obj["max_import_note"] = "\n".join(filter(None, (obj.get("max_import_note"), note)))

    if not created:
        if obj_type != BONE or 'ARMATURE' not in settings[1]:
            reason = SKIPPABLE.get(obj_type) or get_cls_name(source)
            report(node, f"Skipped {reason}: no supported object data or disabled by import options.")
        return []

    for obj in dict.fromkeys(created):
        if not offset.is_identity and obj.type in {'MESH', 'CURVE'}:
            obj.data.transform(offset)
        if obj.type == 'MESH':
            try:
                _, normal_note = apply_saved_normals(obj.data, msh, source, offset, stored_poly)
            except (AttributeError, IndexError, TypeError, ValueError, RuntimeError) as exc:
                normal_note = f"Saved normals could not be applied: {exc}"
            if normal_note:
                notes = (obj.get('max_import_note'), normal_note)
                obj['max_import_note'] = "\n".join(filter(None, notes))
    if geometry_key is not None and len(created) == 1 and created[0].type == 'MESH':
        instances[geometry_key] = created[0].data, created[0].get('max_import_note')
    if source is not msh:
        report(node, "Imported the saved base object. Modifier results may differ.")
    return list(dict.fromkeys(created))


def resolve_world_matrices(nodes, parents, local, report):
    world = {}
    for node in nodes:
        chain = []
        visited = set()
        current = node
        while current in local and current not in world:
            if current in visited:
                parents[chain[-1]] = None
                report(chain[-1], "Ignored a cyclic parent reference.")
                current = None
                break
            visited.add(current)
            chain.append(current)
            current = parents[current]
        matrix = world.get(current, mathutils.Matrix.Identity(4))
        for current in reversed(chain):
            matrix = matrix @ local[current]
            world[current] = matrix
    return world


def layer_collection(layer, layers, collection):
    if layer is None or get_guid(layer) != LAYER:
        return None
    if layer not in layers:
        name_chunk = layer.get_first(0x1010)
        data = getattr(name_chunk, 'raw_data', b'')
        if not data:
            return None
        try:
            name = data.rstrip(b'\0').decode('utf-8')
        except UnicodeDecodeError:
            name = data.rstrip(b'\0').decode('cp1252', errors='replace')
        if not name or name == '0':
            return None
        child = bpy.data.collections.new(name)
        collection.children.link(child)
        layers[layer] = child
    return layers[layer]


def apply_node_matrix(obj, matrix, collection):
    """Preserve a saved static affine transform beyond Blender's TRS basis."""
    obj.matrix_basis = matrix
    basis = obj.matrix_basis.copy()
    if all(abs(a - b) <= 1e-6 * max(1.0, abs(a)) for row, restored in zip(matrix, basis)
           for a, b in zip(row, restored)):
        return False
    if abs(basis.determinant()) <= 1e-12:
        basis = mathutils.Matrix.Identity(4)
        obj.matrix_basis = basis
    if obj.parent is None:
        carrier = bpy.data.objects.new(f"{obj.name} - MAX Transform", None)
        collection.objects.link(carrier)
        carrier.empty_display_size = 0.0
        carrier.hide_select = True
        carrier['max_transform_carrier'] = True
        obj.parent = carrier
    obj.matrix_parent_inverse = matrix @ basis.inverted()
    return True


def apply_target_orientation(context, imported, looks, world_matrices, report):
    if not looks:
        return
    context.view_layer.update()
    for node, (target, _position, roll) in looks.items():
        if target not in world_matrices:
            report(node, "Look-at target was unavailable.")
            continue
        for obj in imported[node]:
            if obj.type not in {'CAMERA', 'LIGHT'}:
                continue
            location, _, scale = obj.matrix_world.decompose()
            direction = world_matrices[target].translation - location
            if direction.length_squared <= 1e-12:
                report(node, "Look-at target coincides with the object.")
                continue
            rotation = direction.to_track_quat('-Z', 'Y')
            if roll:
                rotation @= mathutils.Quaternion((0.0, 0.0, 1.0), roll)
            obj.matrix_world = mathutils.Matrix.LocRotScale(location, rotation, scale)
            if imported.get(target):
                constraint = obj.constraints.new('DAMPED_TRACK')
                constraint.target = imported[target][0]
                constraint.track_axis = 'TRACK_NEGATIVE_Z'


def make_scene(context, settings, mscale, transform, parent, diagnostics):
    from .rig import import_rig_and_animation, read_prs_matrix, saved_prs_controller
    from .scene_objects import finalize_camera, get_look_at

    node_ids = {chunk: idx for idx, chunk in enumerate(parent.children)}

    def report(node, message):
        diagnostics.append(f"{settings[0]} [{node_ids.get(node, '?')}] {get_node_name(node)}: {message}")

    nodes = [
        chunk for chunk in parent.children
        if isinstance(chunk, SceneChunk)
        and (get_guid(chunk) == 0x1 and get_super_id(chunk) == 0x1 or get_node_parent(chunk) is not None)
    ]
    parents = {node: get_node_parent(node) for node in nodes}
    group_nodes = set(parents.values())
    local = {}
    imported = {}
    instances = {}
    looks = {}
    camera_sources = {}
    layers = {}
    node_layers = {}
    collection = context.view_layer.active_layer_collection.collection
    for node in nodes:
        local[node] = mathutils.Matrix.Identity(4)
        try:
            prs, msh, mat, layer = get_matrix_mesh_material(node)
            node_layers[node] = layer
        except (AttributeError, IndexError, TypeError, ValueError) as exc:
            imported[node] = []
            report(node, f"Object references could not be read: {exc}")
            continue
        if transform:
            try:
                look = get_look_at(node)
                if look:
                    looks[node] = look
                    local[node] = mathutils.Matrix.Translation(look[1])
                else:
                    local[node] = read_prs_matrix(prs, get_guid, get_references, create_matrix)
                    saved_prs = saved_prs_controller(prs, get_guid, get_references)
                    if saved_prs is not prs:
                        report(node, f"Read saved PRS from {get_cls_name(prs)}; solver behavior was skipped.")
                    elif prs is not None and get_guid(prs) != 0x2005:
                        report(node, f"Unsupported transform controller {get_cls_name(prs)}; used the default transform.")
            except (AttributeError, IndexError, TypeError, ValueError) as exc:
                report(node, f"Object transform could not be read: {exc}")
        try:
            imported[node] = create_object(
                context, settings, node, msh, mat, transform, instances, report, node in group_nodes,
            )
            if any(obj.type == 'CAMERA' for obj in imported[node]):
                camera_sources[node] = saved_base_object(msh)
        except Exception as exc:
            report(node, f"Import error: {exc}")
            imported[node] = []

    world = resolve_world_matrices(nodes, parents, local, report)
    world_matrices = {node: mscale @ matrix for node, matrix in world.items()}
    length_scale = mscale.col[0].xyz.length
    for node, objs in imported.items():
        parent_node = parents[node]
        while parent_node in parents and not imported.get(parent_node):
            parent_node = parents[parent_node]
        for obj in objs:
            intrinsic = obj.matrix_basis.copy()
            if obj.type == 'FONT' and transform:
                try:
                    intrinsic = object_offset(node) @ intrinsic
                except (AttributeError, TypeError, ValueError):
                    pass  # Object creation already reported the unreadable offset.
            if imported.get(parent_node):
                obj.parent = imported[parent_node][0]
                if parent_node is parents[node]:
                    matrix = local[node] @ intrinsic
                else:
                    matrix = world[parent_node].inverted_safe() @ world[node] @ intrinsic
                    report(node, "Attached to nearest imported ancestor because the original parent was skipped.")
            else:
                matrix = world_matrices[node] @ intrinsic
            if apply_node_matrix(obj, matrix, collection):
                report(node, "Preserved the saved affine matrix with a static parent correction.")
            parent_chunk = node.get_first(0x0960)
            if node in group_nodes and obj.type == 'EMPTY' and parent_chunk and len(parent_chunk.data) >= 8:
                if struct.unpack_from('<I', parent_chunk.data, 4)[0] & 0x40:
                    obj['max_group_head'] = True
            target_layer = layer_collection(node_layers.get(node), layers, collection)
            if target_layer:
                target_layer.objects.link(obj)
                if obj.name in collection.objects:
                    collection.objects.unlink(obj)
            if obj.type == 'CAMERA' and node in camera_sources:
                target = looks[node][0] if node in looks else None
                target_distance = (
                    (world_matrices[target].translation - world_matrices[node].translation).length
                    if target in world_matrices else None
                )
                try:
                    finalize_camera(obj, camera_sources[node], target_distance, length_scale)
                except (AttributeError, IndexError, TypeError, ValueError) as exc:
                    report(node, f"Camera parameters could not be read: {exc}")
            notes = {obj.get('max_import_note', '')}
            if hasattr(obj.data, 'materials'):
                notes.update(
                    material.get('max_import_note', '') for material in obj.data.materials if material is not None
                )
            for note in sorted(notes - {''}):
                for line in note.splitlines():
                    report(node, line)

    apply_target_orientation(context, imported, looks, world_matrices, report)
    import_rig_and_animation(
        context, settings, imported, mscale, world_matrices=world_matrices,
        get_references=get_references, get_guid=get_guid, get_super_id=get_super_id,
        get_node_parent=parents.get, get_node_name=get_node_name, create_matrix=create_matrix,
        get_matrix_mesh_material=get_matrix_mesh_material, report=report, use_transform=transform,
        get_reference=get_reference, object_offset=object_offset,
    )
    return len({obj for objs in imported.values() for obj in objs})


def read_asset_paths(data, version, directory):
    """Read GUIDs and counted UTF-16 strings in FileAssetMetaData2/3."""
    paths = {}
    offset = 0
    while offset < len(data):
        asset_id = data[offset:offset + 16]
        if len(asset_id) != 16:
            raise ValueError("Truncated asset GUID")
        offset += 16
        fields = []
        for _ in range(version):
            length, = struct.unpack_from('<I', data, offset)
            offset += 4
            end = offset + length * 2
            if data[end:end + 2] != b'\0\0':
                raise ValueError("Invalid length or terminator in asset path table")
            fields.append(data[offset:end].decode('utf-16-le'))
            offset = end + 2
        path = fields[1]
        if version == 3 and fields[2]:
            resolved = Path(fields[2].replace('\\', '/'))
            if not path or (resolved.is_absolute() and resolved.is_file()
                            and not (directory / path.replace('\\', '/')).is_file()):
                path = fields[2]
        if path:
            paths[asset_id] = path
    return paths


def read_meta_data(maxfile, filename=None):
    for entry in maxfile.direntries:
        if entry is None:
            continue
        name = entry.name.casefold()
        if name in {'fileassetmetadata2', 'fileassetmetadata3'}:
            with maxfile.openstream(entry.name) as stream:
                directory = Path(filename).absolute().parent if filename else Path.cwd()
                return read_asset_paths(stream.read(), int(name[-1]), directory)
        if name == 'fileassetmetadata':
            return read_chunks(maxfile, entry.name, superId=0xB)
    return []


def read_scene(context, maxfile, settings, mscale, transform, diagnostics):
    global SCENE_LIST, META_DATA
    SCENE_LIST = read_chunks(maxfile, 'Scene', SceneChunk)
    try:
        META_DATA = read_meta_data(maxfile, settings[0])
    except (OSError, ValueError, struct.error) as exc:
        META_DATA = []
        diagnostics.append(f"{settings[0]}: asset paths could not be read: {exc}")
    if not SCENE_LIST:
        raise ValueError("The MAX Scene stream is empty")
    return make_scene(context, settings, mscale, transform, SCENE_LIST[0], diagnostics)


def read(context, filename, mscale, obtypes, search, transform, diagnostics=None):
    global SCENE_LIST, META_DATA
    if diagnostics is None:
        diagnostics = []
    if not is_maxfile(filename):
        raise ValueError("Not a MAX compound file")
    settings = filename, obtypes, search
    reset_material_import()
    maxfile = ImportMaxFile()
    try:
        maxfile.open(filename)
        read_directory(maxfile, filename)
        read_class_directory(maxfile, filename)
        return read_scene(context, maxfile, settings, mscale, transform, diagnostics)
    finally:
        if maxfile.fp is not None:
            maxfile.close()
        SCENE_LIST = []
        META_DATA = []
        reset_material_import()


def load(operator, context, files=(), directory="", filepath="", scale_objects=1.0, use_collection=False,
         use_image_search=True, object_filter=None, use_apply_matrix=True, global_matrix=None):
    mscale = mathutils.Matrix.Scale(scale_objects, 4)
    if global_matrix is not None:
        mscale = global_matrix @ mscale

    if object_filter is None:
        object_filter = {'MATERIAL', 'UV', 'PRIMITIVE', 'EMPTY', 'ARMATURE', 'ANIMATION'}
    paths = [Path(directory) / fl.name for fl in files] if files else [Path(filepath)]
    default_layer = context.view_layer.active_layer_collection
    import_data = (
        bpy.data.objects, bpy.data.collections, bpy.data.meshes, bpy.data.curves,
        bpy.data.cameras, bpy.data.lights, bpy.data.armatures, bpy.data.shape_keys,
        bpy.data.materials, bpy.data.images, bpy.data.actions,
    )
    diagnostics = []
    imported = 0
    if context.window:
        context.window.cursor_set('WAIT')
    try:
        for path in paths:
            existing = [set(blocks) for blocks in import_data]
            selected = tuple(context.selected_objects)
            active = context.view_layer.objects.active
            collection = None
            try:
                if use_collection:
                    collection = bpy.data.collections.new(path.stem)
                    root = context.view_layer.layer_collection
                    root.collection.children.link(collection)
                    context.view_layer.active_layer_collection = root.children[collection.name]
                imported += read(
                    context, str(path), mscale, object_filter, use_image_search, use_apply_matrix, diagnostics,
                )
            except Exception as exc:
                context.view_layer.active_layer_collection = default_layer
                new_ids = {item for blocks, previous in zip(import_data, existing) for item in blocks if item not in previous}
                if new_ids:
                    bpy.data.batch_remove(ids=new_ids)
                collection = None
                for obj in context.selected_objects:
                    obj.select_set(False)
                for obj in selected:
                    obj.select_set(True)
                context.view_layer.objects.active = active
                diagnostics.append(f"{path}: {exc}")
            finally:
                context.view_layer.active_layer_collection = default_layer
                if collection is not None and not collection.all_objects:
                    bpy.data.collections.remove(collection)
    finally:
        if context.window:
            context.window.cursor_set('DEFAULT')

    if diagnostics:
        report = bpy.data.texts.new("MAX Import Report")
        report.write("\n".join(diagnostics) + "\n")
        print(report.as_string())
        operator.report({'WARNING'}, f"Imported {imported} objects with {len(diagnostics)} notes: {report.name}")
    if not imported:
        operator.report({'WARNING'}, "No supported MAX objects were imported")
    return {'FINISHED'} if imported else {'CANCELLED'}
