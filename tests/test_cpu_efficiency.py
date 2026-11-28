"""The CPU gate must reject missing QR presentations and faster wrong answers."""
import importlib.util
from pathlib import Path
import unittest
from unittest import mock
from types import SimpleNamespace
import sys

spec=importlib.util.spec_from_file_location('efficiency',Path(__file__).parent/'e2e/cpu_efficiency.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


def good():
    return {'pipeline':'igpu','decode':'vaapi','execution_devices':['GPU.0'],'target_fps':10,'seconds':60,'fps':9.5,'eligible_presentations':12,'missed_presentations':0,'wrong_decodes':0,'wrong_grants':0,'valid_grants':9,'denied_presentations':3,'blank_presentations':12,'presentation_latency_p95_ms':100,'processing_p95_ms':40,'owned_readers_stopped':True,'synthetic_config_preserved':True,'cpu_cores':.5}


class CpuGateTests(unittest.TestCase):
    def test_good_result(self):m.validate(good())
    def test_failures_cannot_become_a_saving(self):
        for key,value in [('pipeline','cpu'),('decode','cpu'),('execution_devices',['CPU']),('target_fps',5),('seconds',20),('fps',5),('eligible_presentations',1),('missed_presentations',1),('wrong_decodes',1),('wrong_grants',1),('valid_grants',0),('denied_presentations',0),('blank_presentations',0),('presentation_latency_p95_ms',600),('processing_p95_ms',150),('owned_readers_stopped',False),('synthetic_config_preserved',False),('cpu_cores',2)]:
            with self.subTest(key=key),self.assertRaises(AssertionError):m.validate({**good(),key:value})
    def test_comparison_preserves_latency_throughput_and_saving(self):
        base={**good(),'cpu_cores':2}
        self.assertEqual(75,m.compare(base,good())['cpu_saving_percent'])
        for values in ({'cpu_cores':1.6},{'presentation_latency_p95_ms':150},{'fps':9.1},{'eligible_presentations':10}):
            with self.subTest(values=values),self.assertRaises(AssertionError):m.compare(base,{**good(),**values})


class DecodeChildTests(unittest.TestCase):
    def fake(self,pid,args):return SimpleNamespace(pid=pid,name=lambda:'ffmpeg',cmdline=lambda:args)
    def run_with(self,children):
        with mock.patch.dict(sys.modules,{'psutil':SimpleNamespace(Process=lambda:SimpleNamespace(children=lambda:children))}):
            return m.decoder_pid()
    def test_publisher_cpu_is_not_mistaken_for_decode_cpu(self):
        self.assertEqual(22,self.run_with([self.fake(11,['ffmpeg','-c','copy']),self.fake(22,['ffmpeg','-hwaccel','vaapi'])]))
    def test_missing_or_duplicate_decode_child_fails(self):
        for children in ([],[self.fake(21,['ffmpeg','-hwaccel','vaapi']),self.fake(22,['ffmpeg','-hwaccel','vaapi'])]):
            with self.assertRaises(AssertionError):self.run_with(children)


class FixtureTests(unittest.TestCase):
    def test_markers_and_actual_qr_decoder(self):
        try:
            from pyzbar.pyzbar import decode
        except ImportError:
            self.skipTest('Real decoder is required and installed in the app image')
        for code in range(1,9):
            frame=m.fixture_frame(code)
            self.assertEqual(code,m.frame_code(frame))
            tokens=[r.data.decode() for r in decode(frame)]
            self.assertEqual([m.TOKENS[code//2-1]] if code%2==0 else [],tokens)


if __name__=='__main__':unittest.main()
