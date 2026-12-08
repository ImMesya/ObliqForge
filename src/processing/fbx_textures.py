"""Lossless integer PNG normal-convention conversion in new export files only."""
import struct
import zlib
import hashlib
import shutil
from functools import lru_cache
from pathlib import Path
import numpy as np
from fbx_profiles import require, digest


def png_pixels(path):
    data = Path(path).read_bytes()
    require(data[:8] == b'\x89PNG\r\n\x1a\n', 'FBX_NORMAL_PNG_REQUIRED')
    offset = 8; chunks = []; compressed = bytearray()
    while offset < len(data):
        require(offset + 12 <= len(data), 'FBX_PNG_TRUNCATED')
        size = struct.unpack_from('>I', data, offset)[0]; kind = data[offset+4:offset+8]
        end = offset + 12 + size; require(end <= len(data), 'FBX_PNG_TRUNCATED')
        payload = data[offset+8:offset+8+size]
        require(zlib.crc32(kind+payload) & 0xffffffff == struct.unpack_from('>I', data, offset+8+size)[0], 'FBX_PNG_CRC')
        chunks.append((kind, payload))
        if kind == b'IDAT': compressed.extend(payload)
        offset = end
        if kind == b'IEND': break
    require(offset == len(data) and chunks[0][0] == b'IHDR' and chunks[-1][0] == b'IEND', 'FBX_PNG_LAYOUT')
    width, height, depth, color, compression, filtering, interlace = struct.unpack('>IIBBBBB', chunks[0][1])
    require(0 < width <= 4096 and 0 < height <= 4096 and depth in (8,16) and color in (2,6)
            and compression == filtering == interlace == 0, 'FBX_NORMAL_PNG_UNSUPPORTED')
    channels = 3 if color == 2 else 4; pixel_bytes = channels * (depth//8); stride = width * pixel_bytes
    expected = height * (stride+1); decoder = zlib.decompressobj()
    raw = decoder.decompress(bytes(compressed), expected+1)
    require(len(raw) == expected and decoder.eof and not decoder.unused_data, 'FBX_PNG_DECOMPRESSED_SIZE')
    decoded = np.empty((height,stride),np.uint8); previous = np.zeros(stride,np.uint8)
    for y in range(height):
        start=y*(stride+1); method=raw[start]; scan=bytearray(raw[start+1:start+1+stride])
        require(method in range(5), 'FBX_PNG_FILTER')
        if method in (0,1,2):
            row=np.frombuffer(scan,np.uint8)
            if method==1:row=np.cumsum(row.reshape(-1,pixel_bytes),axis=0,dtype=np.uint64).astype(np.uint8).ravel()
            elif method==2:row=row+previous
            decoded[y]=row;previous=decoded[y];continue
        for x in range(stride):
            a=scan[x-pixel_bytes] if x>=pixel_bytes else 0;b=int(previous[x]);c=int(previous[x-pixel_bytes]) if x>=pixel_bytes else 0
            if method==1: value=a
            elif method==2: value=b
            elif method==3: value=(a+b)//2
            elif method==4:
                p=a+b-c;pa=abs(p-a);pb=abs(p-b);pc=abs(p-c);value=a if pa<=pb and pa<=pc else b if pb<=pc else c
            else:value=0
            scan[x]=(scan[x]+value)&255
        decoded[y]=np.frombuffer(scan,np.uint8);previous=decoded[y]
    pixels=decoded.reshape(height,width,channels) if depth==8 else decoded.copy().view('>u2').reshape(height,width,channels)
    return pixels,chunks,depth


def write_png(path, pixels, chunks, depth):
    rows=np.ascontiguousarray(pixels.astype(np.uint8 if depth==8 else '>u2')).view(np.uint8).reshape(pixels.shape[0],-1)
    compressed=zlib.compress(b''.join(b'\0'+row.tobytes() for row in rows),6)
    output=bytearray(b'\x89PNG\r\n\x1a\n');written=False
    for kind,payload in chunks:
        if kind==b'IDAT':
            if written:continue
            payload=compressed;written=True
        output.extend(struct.pack('>I',len(payload))+kind+payload+struct.pack('>I',zlib.crc32(kind+payload)&0xffffffff))
    Path(path).write_bytes(output)


def invert_green(source, destination):
    require(Path(source).resolve()!=Path(destination).resolve(), 'FBX_NORMAL_SOURCE_IMMUTABLE')
    before=digest(source);pixels,chunks,depth=png_pixels(source);changed=pixels.copy()
    changed[:,:,1]=(2**depth-1)-changed[:,:,1]
    write_png(destination,changed,chunks,depth)
    after,_,_=png_pixels(destination)
    require(np.array_equal(after,changed) and digest(source)==before, 'FBX_NORMAL_CONVERSION_FAILED')
    return {'policy':'integer-green-inversion/1','source_sha256':before,'output_sha256':digest(destination),
            'bit_depth':depth,'pixels':int(pixels.shape[0]*pixels.shape[1]),
            'formula':'G_out = (2^bit_depth-1) - G_in','x_z_alpha_unchanged':True,'source_unchanged':True}


def sample_normals(path, uv, convention):
    pixels,depth=cached_pixels(str(Path(path).resolve()),digest(path));height,width=pixels.shape[:2]
    x=np.minimum(np.floor(np.mod(uv[:,0],1)*width).astype(int),width-1)
    y=np.minimum(np.floor((1-np.mod(uv[:,1],1))*height).astype(int),height-1)
    vectors=pixels[y,x,:3].astype(float)/(2**depth-1)*2-1
    if convention=='DirectX':vectors[:,1]*=-1
    else:require(convention=='OpenGL','FBX_NORMAL_CONVENTION')
    length=np.linalg.norm(vectors,axis=1,keepdims=True);require(np.all(length>1e-8),'FBX_ZERO_NORMAL_PIXEL')
    return vectors/length


@lru_cache(maxsize=2)
def cached_pixels(path, expected_sha256):
    pixels,_,depth=png_pixels(path)
    require(digest(path)==expected_sha256,'FBX_NORMAL_CHANGED_DURING_READ')
    pixels.flags.writeable=False
    return pixels,depth


def normal_pixel_contract(path, convention):
    pixels,depth=cached_pixels(str(Path(path).resolve()),digest(path))
    if convention=='DirectX':
        pixels=pixels.copy();pixels[:,:,1]=(2**depth-1)-pixels[:,:,1]
    else:require(convention=='OpenGL','FBX_NORMAL_CONVENTION')
    return {'sha256':hashlib.sha256(np.ascontiguousarray(pixels).tobytes()).hexdigest(),
            'width':pixels.shape[1],'height':pixels.shape[0],'channels':pixels.shape[2],
            'bit_depth':depth,'canonical_convention':'OpenGL','scope':'Exact decoded integer pixels; includes X/Y/Z/alpha, independent of PNG compression'}


def opaque_color_copy(source, destination):
    """Discard unused coverage alpha only; RGB integers/color metadata unchanged."""
    before=digest(source);pixels,chunks,depth=png_pixels(source);maximum=2**depth-1
    nonopaque=int(np.count_nonzero(pixels[:,:,3]!=maximum)) if pixels.shape[2]==4 else 0
    contract={'sha256':hashlib.sha256(np.ascontiguousarray(pixels[:,:,:3]).tobytes()).hexdigest(),
        'width':pixels.shape[1],'height':pixels.shape[0],'bit_depth':depth,'scope':'Exact decoded integer RGB, excluding alpha'}
    if nonopaque:
        changed=[]
        for kind,payload in chunks:
            if kind==b'IHDR':payload=struct.pack('>IIBBBBB',pixels.shape[1],pixels.shape[0],depth,2,0,0,0)
            elif kind==b'sBIT':payload=payload[:3]
            elif kind==b'tRNS':continue
            changed.append((kind,payload))
        write_png(destination,pixels[:,:,:3],changed,depth)
        actual,actual_chunks,actual_depth=png_pixels(destination)
        require(actual_depth==depth and actual.shape[2]==3 and np.array_equal(actual,pixels[:,:,:3]),'FBX_COLOR_RGB_CHANGED')
        color_keys=(b'gAMA',b'cHRM',b'sRGB',b'iCCP',b'cICP')
        color_metadata=[(kind,payload) for kind,payload in chunks if kind in color_keys]
        require(color_metadata==[(kind,payload) for kind,payload in actual_chunks if kind in color_keys],'FBX_COLOR_METADATA_CHANGED')
        conversion={'policy':'discard-unused-coverage-alpha-for-opaque-material/1','source_sha256':before,
            'output_sha256':digest(destination),'source_channels':4,'output_channels':3,'nonopaque_alpha_pixels':nonopaque,
            'source_alpha_min':int(pixels[:,:,3].min()),'source_alpha_max':int(pixels[:,:,3].max()),
            'rgb_pixels_unchanged':True,'rgb_contract':contract,'composited':False,'source_unchanged':True,
            'color_metadata_unchanged':[kind.decode() for kind,_ in color_metadata]}
    else:
        shutil.copyfile(source,destination);conversion=None
    require(digest(source)==before,'FBX_SOURCE_TEXTURE_CHANGED')
    return conversion,contract
