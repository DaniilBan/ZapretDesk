import hashlib
import json
from pathlib import Path
import secrets
import socket
import struct
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from zapretdesk.core import Cancelled, atomic_json
from zapretdesk.telegram import (TG_EXE, PORTABLE, PROFILES, TgStore, TgController,
    TgProbe, connection_values, proxy_link, tg_probe, validate_exe, tg_release)


def exe(root):
    root.mkdir(parents=True,exist_ok=True)
    b=bytearray(256)
    b[:2]=b'MZ'
    b[0x3c:0x40]=struct.pack('<I',0x80)
    b[0x80:0x86]=b'PE\0\0\x64\x86'
    (root/TG_EXE).write_bytes(b)
    return root


class TelegramStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store=TgStore(Path(self.tmp.name)/'tg')

    def test_x64_pe_required(self):
        path=exe(self.store.current)/TG_EXE
        validate_exe(path)
        data=bytearray(path.read_bytes());data[0x84:0x86]=b'\xaa\x64';path.write_bytes(data)
        with self.assertRaises(ValueError):validate_exe(path)

    def test_preserve_secret_port_and_unknown_keys_on_update(self):
        exe(self.store.current)
        cfg=self.store.config()
        cfg.update(port=2345,custom_future_key=42,check_updates=True)
        self.store.write_config(cfg)
        prepared=exe(self.store.base/'stage')
        self.store.preserve_config(prepared)
        backup=self.store.commit(prepared)
        actual=self.store.config()
        self.assertEqual(actual['secret'],cfg['secret'])
        self.assertEqual(actual['port'],2345)
        self.assertEqual(actual['custom_future_key'],42)
        self.assertFalse(actual['check_updates'])
        self.assertEqual(json.loads((backup/PORTABLE/'config.json').read_text())['secret'],cfg['secret'])

    def test_initial_install_creates_portable_config(self):
        prepared=exe(self.store.base/'stage')
        self.store.preserve_config(prepared)
        self.store.commit(prepared)
        self.assertEqual(len(self.store.config()['secret']),32)
        self.assertEqual(self.store.config()['host'],'127.0.0.1')

    def test_connection_link_and_validation(self):
        cfg=self.store.config()
        link=proxy_link(cfg)
        self.assertIn('server=127.0.0.1',link)
        self.assertIn('secret=dd'+cfg['secret'],link)
        for bad in [dict(cfg,port=True),dict(cfg,port=0),dict(cfg,secret='x'*32),dict(cfg,host='example.com')]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):connection_values(bad)

    def test_release_selects_exact_windows_x64_asset(self):
        with patch('zapretdesk.telegram.session') as s:
            response=s.return_value.__enter__.return_value.get.return_value
            response.json.return_value={'tag_name':'v1.11.1','assets':[
                {'name':'TgWsProxy_windows_arm64.exe','state':'uploaded'},
                {'name':TG_EXE,'state':'uploaded'}]}
            self.assertEqual(tg_release()['asset']['name'],TG_EXE)


class FakeEngine:
    def __init__(self):self.active=True
    def assert_exclusive(self):pass
    def running(self):return self.active
    def start(self,root,cancel):self.active=True
    def stop(self):self.active=False


class TelegramControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=TgStore(Path(self.tmp.name))
        exe(self.store.current)
        self.original=self.store.config();self.store.write_config(self.original)
        self.engine=FakeEngine()

    def test_success_keeps_secret_and_selected_profile(self):
        calls=[]
        def probe(cfg,cancel,dc):
            calls.append(cfg['dc_ip'])
            return TgProbe(cfg['dc_ip']==[],True,'result')
        ctl=TgController(self.store,self.engine,lambda s:None,probe,lambda c:True)
        ctl.search(threading.Event())
        self.assertEqual(self.store.config()['dc_ip'],[])
        self.assertEqual(self.store.config()['secret'],self.original['secret'])
        self.assertEqual(calls.count([]),2)

    def test_cancel_restores_original_and_running_state(self):
        def probe(*args):raise Cancelled()
        ctl=TgController(self.store,self.engine,lambda s:None,probe,lambda c:True)
        with self.assertRaises(Cancelled):ctl.search(threading.Event())
        self.assertEqual(self.store.config(),self.original)
        self.assertTrue(self.engine.active)

    def test_all_fail_restores_off_state(self):
        self.engine.active=False
        ctl=TgController(self.store,self.engine,lambda s:None,
                         lambda *a:TgProbe(False,True,'fail'),lambda c:True)
        with self.assertRaises(RuntimeError):ctl.search(threading.Event())
        self.assertFalse(self.engine.active)
        self.assertEqual(self.store.config(),self.original)

    def test_rotates_after_success_and_preserves_live_config(self):
        ctl=TgController(self.store,self.engine,lambda s:None)
        for i in range(5):
            atomic_json(self.store.current/'.zapretdesk.json',{'tag':str(i)})
            ctl.replace(exe(self.store.base/'stage'),threading.Event())
        tags=[json.loads((p/'.zapretdesk.json').read_text())['tag'] for p in self.store.history.snapshots()]
        self.assertEqual(tags,['4','3'])
        self.store.history.clear(self.store.history.snapshots())
        self.assertEqual(self.store.config()['secret'],self.original['secret'])
        self.assertTrue(self.engine.active)

    def test_new_binary_launch_failure_rolls_back(self):
        for _ in range(3):
            exe(self.store.history.destination())
        copies=self.store.history.snapshots()
        prepared=exe(self.store.base/'stage')
        atomic_json(self.store.current/'.zapretdesk.json',{'tag':'old'})
        atomic_json(prepared/'.zapretdesk.json',{'tag':'new'})
        real_start=self.engine.start
        count=[]
        def start(root,cancel):
            count.append(1)
            if len(count)==1:raise RuntimeError('new binary failed')
            real_start(root,cancel)
        self.engine.start=start
        ctl=TgController(self.store,self.engine,lambda s:None)
        with self.assertRaises(RuntimeError):ctl.replace(prepared,threading.Event())
        self.assertEqual(self.store.version(),'old')
        self.assertEqual(self.store.history.snapshots(),copies)
        self.assertTrue(self.engine.active)


def receive(sock,n):
    out=b''
    while len(out)<n:
        data=sock.recv(n-len(out))
        if not data:raise ConnectionError()
        out+=data
    return out


class MTProtoSocketTests(unittest.TestCase):
    def roundtrip(self,wrong_nonce=False):
        listener=socket.socket()
        listener.bind(('127.0.0.1',0));listener.listen()
        secret=secrets.token_bytes(16)
        errors=[]
        def serve():
            try:
                with listener,listener.accept()[0] as client:
                    client.settimeout(3)
                    header=receive(client,64)
                    decrypt=Cipher(algorithms.AES(hashlib.sha256(header[8:40]+secret).digest()),
                                   modes.CTR(header[40:56])).decryptor()
                    clear=decrypt.update(header)
                    self.assertEqual(clear[56:60],b'\xdd'*4)
                    self.assertEqual(struct.unpack('<h',clear[60:62])[0],2)
                    size=struct.unpack('<I',decrypt.update(receive(client,4)))[0]
                    query=decrypt.update(receive(client,size))
                    self.assertEqual(query[20:24],struct.pack('<I',0xbe7e8ef1))
                    nonce=secrets.token_bytes(16) if wrong_nonce else query[24:40]
                    body=struct.pack('<I',0x05162463)+nonce+secrets.token_bytes(16)
                    body+=b'\x08'+b'\x01'*8+b'\0'*3+struct.pack('<IIQ',0x1cb5c415,1,123)
                    answer=struct.pack('<QQI',0,1,len(body))+body
                    reverse=header[::-1]
                    encrypt=Cipher(algorithms.AES(hashlib.sha256(reverse[8:40]+secret).digest()),
                                   modes.CTR(reverse[40:56])).encryptor()
                    wire=encrypt.update(struct.pack('<I',len(answer))+answer)
                    for i in range(0,len(wire),3):client.sendall(wire[i:i+3])
            except Exception as e:errors.append(e)
        thread=threading.Thread(target=serve,daemon=True)
        port=listener.getsockname()[1]
        thread.start()
        result=tg_probe({'host':'127.0.0.1','port':port,'secret':secret.hex()},threading.Event())
        thread.join(4)
        self.assertFalse(errors,errors)
        return result

    def test_valid_encrypted_fragmented_reply_passes(self):
        result=self.roundtrip()
        self.assertTrue(result.local)
        self.assertTrue(result.ok,result.detail)

    def test_open_port_with_wrong_nonce_does_not_pass(self):
        result=self.roundtrip(True)
        self.assertTrue(result.local)
        self.assertFalse(result.ok)

    def test_cancel_before_network(self):
        event=threading.Event();event.set()
        with self.assertRaises(Cancelled):tg_probe({},event)


if __name__=='__main__':unittest.main()
