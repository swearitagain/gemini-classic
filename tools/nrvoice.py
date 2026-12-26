"""Minimal NRVOICE1 writer. All PCM frames use 48 kHz, one channel."""
import struct, math, hashlib, os, shutil, subprocess
from pathlib import Path
from struct import pack, unpack_from
RATE=48000
PRE=312
DUR=960
VHEADER=struct.Struct('<8sIIIIIfII')
RECORD=struct.Struct('<6I')
def need(value,msg):
    if not value:raise ValueError(msg)
def digest(b):
    return hashlib.sha256(b).digest()
def packets(ogg):
    cur=bytearray(); i=0
    while i<len(ogg):
        need(ogg[i:i+4]==b'OggS','bad Ogg stream')
        n=ogg[i+26]; segments=ogg[i+27:i+27+n]; i+=27+n
        for size in segments:
            cur.extend(ogg[i:i+size]);i+=size
            if size!=255:
                yield bytes(cur)
                cur.clear()
    need(not cur and i==len(ogg),'broken page')
def encode(x):
    # libsndfile can choose SILK for very short breath noises. Always request full-band CELT.
    ffmpeg=os.environ.get('GEMINI_FFMPEG') or shutil.which('ffmpeg')
    need(ffmpeg,'Set GEMINI_FFMPEG to a local FFmpeg with libopus')
    cmd=[ffmpeg,'-hide_banner','-nostdin','-v','error','-threads','1',
        '-f','f32le','-ar','48000','-ac','1','-i','pipe:0','-map_metadata','-1','-vn',
        '-c:a','libopus','-application','audio','-cutoff','20000','-frame_duration','20',
        '-b:a','128k','-vbr','off','-ar','48000','-ac','1','-f','ogg','pipe:1']
    r=subprocess.run(cmd,input=x.astype('<f4',copy=False).tobytes(),capture_output=True,timeout=30,
                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    need(r.returncode==0,r.stderr.decode('utf-8','replace') or 'Opus encoding failed')
    header,tags,*block=packets(r.stdout)
    need(header[:10]==b'OpusHead\x01\x01' and unpack_from('<H',header,10)[0]==PRE and tags.startswith(b'OpusTags'),'unexpected header')
    need(len(block)==math.ceil((len(x)+PRE)/DUR),'unexpected packet duration')
    need(all(0<len(b)<=1275 and b[0]==0xf8 for b in block),'Expected full-band mono 20 ms CELT frames')
    return b''.join(pack('<H',len(b))+b for b in block)
def build(ident,name,rows,gain=1.,icon=None):
    need(0<=ident<=999999 and 0<gain<=2.5 and 0<len(rows)<1000,'header')
    name=name.encode('utf8')
    need(0<len(name)<=182,'name')
    seen={};records=[];data=bytearray()
    for media,cat,n,payload in rows:
        need(0<=cat<18 and n>0,'entry')
        if media in seen:
            offset,frames,old=seen[media]
            need(old==payload and n==frames,'inconsistent duplicate ID')
        else:
            offset=256+24*len(rows)+len(data);data.extend(payload)
            seen[media]=(offset,n,payload)
        records.append(RECORD.pack(media,cat,offset,len(payload),n,int.from_bytes(digest(payload)[:4],'little')))
    body=b''.join(records)+data
    hdr=VHEADER.pack(b'NRVOICE1',ident,0,ident if icon is None else icon,len(rows),256+len(body),gain,PRE,len(name))
    hdr=(hdr+name).ljust(224,b'\0')
    return hdr+digest(hdr+body)+body
