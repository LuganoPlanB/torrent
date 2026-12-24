"""Actual XTest keyboard/mouse journey against a private loopback session."""
import argparse
import ctypes as C
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time

PROJECT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(PROJECT/'scripts'))
sys.path.insert(0,str(PROJECT/'tests'))
from session import SessionClient,SessionOwner,lock_file
from test_session import fixture,wait_for


class Input:
    def __init__(self):
        self.x=C.CDLL('libX11.so.6');self.xt=C.CDLL('libXtst.so.6')
        self.x.XOpenDisplay.argtypes=[C.c_char_p];self.x.XOpenDisplay.restype=C.c_void_p
        self.display=self.x.XOpenDisplay(None)
        if not self.display:raise RuntimeError('No authenticated owned display')
        self.x.XDefaultRootWindow.argtypes=[C.c_void_p];self.x.XDefaultRootWindow.restype=C.c_ulong
        self.root=self.x.XDefaultRootWindow(self.display)
        self.x.XQueryTree.argtypes=[C.c_void_p,C.c_ulong,C.POINTER(C.c_ulong),C.POINTER(C.c_ulong),C.POINTER(C.POINTER(C.c_ulong)),C.POINTER(C.c_uint)]
        self.x.XFetchName.argtypes=[C.c_void_p,C.c_ulong,C.POINTER(C.c_void_p)]
        self.x.XFree.argtypes=[C.c_void_p]
        self.x.XStringToKeysym.argtypes=[C.c_char_p];self.x.XStringToKeysym.restype=C.c_ulong
        self.x.XKeysymToKeycode.argtypes=[C.c_void_p,C.c_ulong];self.x.XKeysymToKeycode.restype=C.c_uint
        self.xt.XTestFakeKeyEvent.argtypes=[C.c_void_p,C.c_uint,C.c_int,C.c_ulong]
        self.xt.XTestFakeMotionEvent.argtypes=[C.c_void_p,C.c_int,C.c_int,C.c_int,C.c_ulong]
        self.xt.XTestFakeButtonEvent.argtypes=[C.c_void_p,C.c_uint,C.c_int,C.c_ulong]
        self.x.XFlush.argtypes=[C.c_void_p]
        self.x.XSetInputFocus.argtypes=[C.c_void_p,C.c_ulong,C.c_int,C.c_ulong]
        self.x.XTranslateCoordinates.argtypes=[C.c_void_p,C.c_ulong,C.c_ulong,C.c_int,C.c_int,C.POINTER(C.c_int),C.POINTER(C.c_int),C.POINTER(C.c_ulong)]
        self.x.XCloseDisplay.argtypes=[C.c_void_p]
    def find(self,parent=None):
        parent=self.root if parent is None else parent
        root=C.c_ulong();up=C.c_ulong();children=C.POINTER(C.c_ulong)();count=C.c_uint()
        if not self.x.XQueryTree(self.display,parent,C.byref(root),C.byref(up),C.byref(children),C.byref(count)):return None
        values=[children[i] for i in range(count.value)]
        if children:self.x.XFree(children)
        for window in values:
            name=C.c_void_p();self.x.XFetchName(self.display,window,C.byref(name))
            title=C.string_at(name).decode(errors='replace') if name.value else ''
            if name.value:self.x.XFree(name)
            if title=='planb-torrent':return window
            child=self.find(window)
            if child:return child
        return None
    def press(self,name,down):
        code=self.x.XKeysymToKeycode(self.display,self.x.XStringToKeysym(name.encode()))
        if not code:raise RuntimeError('No native keycode for '+name)
        self.xt.XTestFakeKeyEvent(self.display,code,down,0)
    def key(self,name,control=False,alt=False):
        if control:self.press('Control_L',1)
        if alt:self.press('Alt_L',1)
        self.press(name,1);self.press(name,0)
        if control:self.press('Control_L',0)
        if alt:self.press('Alt_L',0)
        self.x.XFlush(self.display);time.sleep(.12)
    def type(self,text):
        shifted={'_':'minus',':':'semicolon','+':'equal','#':'3'}
        plain={'/':'slash','.':'period','-':'minus',' ':'space'}
        for char in text:
            shift=char.isupper() or char in shifted
            if shift:self.press('Shift_L',1)
            name=shifted.get(char,plain.get(char,char.lower()))
            self.press(name,1);self.press(name,0)
            if shift:self.press('Shift_L',0)
        self.x.XFlush(self.display);time.sleep(.2)
    def click(self,window,rect):
        x=C.c_int();y=C.c_int();child=C.c_ulong()
        self.x.XTranslateCoordinates(self.display,window,self.root,0,0,C.byref(x),C.byref(y),C.byref(child))
        self.xt.XTestFakeMotionEvent(self.display,-1,x.value+int(rect[0]+rect[2]/2),y.value+int(rect[1]+rect[3]/2),0)
        self.xt.XTestFakeButtonEvent(self.display,1,1,0);self.xt.XTestFakeButtonEvent(self.display,1,0,0)
        self.x.XFlush(self.display);time.sleep(.2)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--binary',type=Path,required=True);p.add_argument('--engine',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--inside',action='store_true');a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    if not a.inside:
        command=['bwrap','--unshare-user','--unshare-net','--unshare-pid','--die-with-parent','--uid','0','--gid','0','--cap-add','CAP_NET_ADMIN','--ro-bind','/','/','--bind',str(a.output),str(a.output),'--dev','/dev','--proc','/proc',sys.executable,str(Path(__file__).resolve()),'--binary',str(a.binary),'--engine',str(a.engine),'--output',str(a.output),'--inside']
        return subprocess.run(command).returncode
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as control:fcntl.ioctl(control,0x8914,struct.pack('16sH14x',b'lo',0x1|0x40))
    assert {name for _,name in socket.if_nameindex()}=={'lo'}
    torrent,payload,identity=fixture(a.output)
    seedroot=a.output/'seed';seedroot.mkdir(mode=0o700);(seedroot/'data').mkdir(mode=0o700);(seedroot/'data/payload').write_bytes(payload)
    with socket.socket() as reserve:reserve.bind(('127.0.0.1',0));port=reserve.getsockname()[1]
    statepath=a.output/'gui-state.json';events=[]
    def state():
        try:return json.loads(statepath.read_text())
        except (OSError,ValueError):return {}
    def expect(predicate,seconds=15):return wait_for(lambda:predicate(state()) and state(),seconds)
    with SessionOwner(seedroot,a.engine,peer_port=port) as seed,SessionOwner(a.output/'download',a.engine) as owner:
        seeder=SessionClient(seed.directory);seeder.add(torrent);seeder.resume(identity);wait_for(lambda:seeder.status(identity)['complete'])
        client=SessionClient(owner.directory);client._rpc('throttle.global_down.max_rate.set','',262144)
        with (a.output/'gui.log').open('wb') as log:
            gui=subprocess.Popen([str(a.binary),'--session',str(owner.directory),'--state-output',str(statepath)],stdout=log,stderr=subprocess.STDOUT)
            held=None;input=None;engine_stopped=False
            try:
                input=Input();window=wait_for(input.find)
                input.x.XSetInputFocus(input.display,window,2,0);input.x.XFlush(input.display)
                expect(lambda s:s.get('connected') and not s.get('busy'))
                input.key('o',control=True);expect(lambda s:s.get('dialog'))
                input.type(str(torrent));expect(lambda s:s.get('draft')==str(torrent))
                held=lock_file(owner.directory/'commands.lock')
                input.click(window,state()['targets']['confirm']);pending=expect(lambda s:s.get('busy'))
                first=pending['frames'];input.key('Escape');assert state()['dialog'];time.sleep(.35);assert state()['frames']>first+5
                os.close(held);held=None
                added=expect(lambda s:len(s.get('rows',[]))==1 and not s.get('dialog'))
                assert not added['rows'][0]['started'] and added['selected']==identity and added['focus']=='transfers'
                events.append('native Ctrl-O, typed path, mouse Add; pending UI kept rendering; stopped snapshot acknowledged')
                input.key('r');expect(lambda s:s.get('rows') and s['rows'][0]['started'])
                expect(lambda s:not s.get('polling') and not s.get('busy'))
                owner.process.send_signal(signal.SIGSTOP);engine_stopped=True
                input.key('F5');polling=expect(lambda s:s.get('polling') and not s.get('busy'))
                input.key('p');queued=expect(lambda s:s.get('polling') and s.get('busy'))
                input.key('r');time.sleep(1.05)
                assert state()['frames']>queued['frames']+20
                owner.process.send_signal(signal.SIGCONT);engine_stopped=False
                expect(lambda s:s.get('rows') and not s['rows'][0]['started'] and not s.get('busy'))
                input.key('r');expect(lambda s:s.get('rows') and s['rows'][0]['started'])
                events.append('poll held over one second; native Pause queues selected ID once, competing Resume suppressed; UI keeps rendering and Pause executes after poll')
                cli=subprocess.run([sys.executable,str(PROJECT/'scripts/cli.py'),'--session',str(owner.directory),'pause',identity],check=True,capture_output=True,text=True)
                (a.output/'cli-pause.json').write_text(cli.stdout)
                expect(lambda s:s.get('rows') and not s['rows'][0]['started'])
                expect(lambda s:not s.get('busy'));input.click(window,state()['targets']['resume'])
                expect(lambda s:s.get('rows') and s['rows'][0]['started']);wait_for(lambda:client.status(identity)['active'])
                client._rpc('add_peer',identity,f'127.0.0.1:{port}')
                completed=expect(lambda s:s.get('rows') and s['rows'][0]['complete'],60)
                actual=(owner.directory/'data/payload').read_bytes();assert actual==payload
                cli=subprocess.run([sys.executable,str(PROJECT/'scripts/cli.py'),'--session',str(owner.directory),'status',identity],check=True,capture_output=True,text=True)
                final=json.loads(cli.stdout);assert final['result']['complete']==1 and final['result']['completed_bytes']==len(payload)
                (a.output/'cli-complete.json').write_text(cli.stdout)
                events.append('native R; CLI pause observed in GUI; mouse Resume; GUI and CLI complete with byte-identical local payload')
                expect(lambda s:not s.get('polling') and not s.get('busy'))
                owner.process.send_signal(signal.SIGSTOP);engine_stopped=True
                input.key('F5');expect(lambda s:not s.get('connected') and bool(s.get('error')))
                assert state()['rows'][0]['complete']
                owner.process.send_signal(signal.SIGCONT);engine_stopped=False
                expect(lambda s:s.get('connected') and not s.get('error'))
                events.append('real RPC timeout retains completed rows; subsequent successful poll clears connection error')
                def capture(name):
                    # Let ImGui's auto-size settle after a state/error changes height.
                    settled=state()['frames'];expect(lambda s:s.get('frames',0)>settled+10)
                    before=state().get('captures',0);input.key('F12');expect(lambda s:s.get('captures',0)>before)
                    shutil.copyfile(str(statepath)+'.ppm',a.output/(name+'.ppm'))
                capture('completed-list')
                missing=str(a.output/('missing-'+1200*'z'+'.torrent'))
                input.key('o',control=True);expect(lambda s:s.get('dialog'));assert not state().get('error');input.type(missing)
                expect(lambda s:s.get('draft')==missing);capture('add-dialog')
                input.click(window,state()['targets']['confirm']);failed=expect(lambda s:bool(s.get('error')) and not s.get('busy'))
                assert failed['dialog'] and len(failed['error'])>1000
                assert all(0<failed['targets'][key][1] and sum(failed['targets'][key][1::2])<768 for key in ('confirm','cancel'))
                capture('add-error');input.key('Escape')
                expect(lambda s:not s.get('dialog') and s.get('focus')=='transfers' and s.get('selected')==identity)
                expect(lambda s:not s.get('error'))
                events.append('native long-path add error scrolls only in dialog with usable controls; Escape restores transfer focus and selection without duplicate error')
                input.key('F4',alt=True);assert gui.wait(timeout=12)==0
                result={'exit':0,'events':events,'id':identity,'bytes':len(actual),'sha256':hashlib.sha256(actual).hexdigest(),'gui_complete':completed['rows'][0],'cli_complete':final,'network':Path('/proc/net/route').read_text(),'input':'real XTest keyboard and mouse to SDL window','owner':'test fixture only; desktop starts no owner'}
                (a.output/'result.json').write_text(json.dumps(result,indent=2)+'\n')
            finally:
                if engine_stopped:owner.process.send_signal(signal.SIGCONT)
                if held is not None:os.close(held)
                if gui.poll() is None:gui.terminate();gui.wait(timeout=12)
                if input:input.x.XCloseDisplay(input.display)
    print('PASS native keyboard/mouse + CLI shared transfer, pending/error/focus/content/teardown')
    return 0

if __name__=='__main__':raise SystemExit(main())
