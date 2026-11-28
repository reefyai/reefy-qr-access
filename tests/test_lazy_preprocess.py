"""Preserve every fallback image while avoiding all work on first-pass hits."""
import importlib.util
from pathlib import Path
from types import FunctionType
import unittest
from unittest import mock
import numpy as np
import qr_live as qr

spec=importlib.util.spec_from_file_location('eager_baseline',Path(__file__).parent/'fixtures/preprocess_eager.py')
old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
eager=FunctionType(old.preprocess_variants.__code__,qr.__dict__)


class LazyPreprocessTests(unittest.TestCase):
    def test_unmodified_baseline_does_expensive_work_before_first_decode(self):
        crop=np.full((160,160,3),220,np.uint8)
        with mock.patch.object(qr,'preprocess_variants',eager),mock.patch.object(qr.cv2,'cvtColor',side_effect=RuntimeError('expensive preprocessing')):
            with self.assertRaisesRegex(RuntimeError,'expensive preprocessing'):
                qr.decode_with_preprocess(lambda frame:['synthetic-token'],crop)

    def test_first_pass_does_not_compute_any_fallback(self):
        crop=np.full((160,160,3),220,np.uint8)
        with mock.patch.object(qr.cv2,'cvtColor',side_effect=RuntimeError('expensive preprocessing')):
            self.assertEqual(['synthetic-token'],qr.decode_with_preprocess(lambda frame:['synthetic-token'],crop))

    def test_all_fallback_pixels_and_order_match_the_unmodified_baseline(self):
        for shape in ((180,220,3),(64,64,3)):
            crop=np.random.default_rng(42).integers(0,256,shape,dtype=np.uint8)
            before=eager(crop);after=list(qr.preprocess_variants(crop))
            self.assertEqual(len(before),len(after))
            for a,b in zip(before,after):self.assertTrue(np.array_equal(a,b))
            for wanted in range(len(after)):
                calls=[]
                def decode(image):
                    calls.append(image)
                    return ['synthetic-token'] if len(calls)==wanted+1 else []
                self.assertEqual(['synthetic-token'],qr.decode_with_preprocess(decode,crop))
                self.assertEqual(wanted+1,len(calls))


if __name__=='__main__':unittest.main()
