"""Internal dev-hardware runner for the committed synthetic CPU gate.

The protected operator hardware adapter calls run() on the approved dev device.
No SSH endpoints, fleet config, camera URLs or credentials belong in this file.
"""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import time

LABEL='reefy.qr-cpu-qualification'
GIB=1024**3


def command(*args,**kwargs):
    return subprocess.run(list(args),text=True,capture_output=True,check=True,**kwargs)


def available():
    return next(int(l.split()[1])*1024 for l in Path('/proc/meminfo').read_text().splitlines() if l.startswith('MemAvailable:'))


def peers():
    ids=command('docker','ps','-q').stdout.split()
    if not ids:return {}
    return {x['Id']:x['State']['StartedAt'] for x in json.loads(command('docker','inspect',*ids).stdout)}


def run(root,output,*,image,model_container,mediamtx,profiles):
    root=Path(root).resolve();output=Path(output).resolve()
    assert output.is_absolute() and not output.exists()
    output.mkdir(mode=0o700)
    assert available()>=6*GIB, 'Insufficient host RAM before isolated QR qualification'
    assert shutil.disk_usage(output).free>=4*GIB
    assert re.fullmatch(r'.+@sha256:[a-f0-9]{64}',image), 'Use an immutable published image digest'
    image_info=json.loads(command('docker','image','inspect',image).stdout)[0]
    before=peers();token=secrets.token_hex(6);name='qr-cpu-'+token
    model_volume=name+'-models';volume_created=False
    result={'status':'failed','image':image,'image_id':image_info['Id'],'profiles':{},'source_sha256':{str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*.py')},'scope':'Synthetic RTSP/QR and in-process actuator; no live doors or fleet data'}
    try:
        command('docker','volume','create','--label',LABEL+'='+token,model_volume);volume_created=True
        mount=Path(json.loads(command('docker','volume','inspect',model_volume).stdout)[0]['Mountpoint'])
        command('docker','cp',model_container+':/models/qrdet-n_openvino_model',str(mount))
        assert (mount/'qrdet-n_openvino_model').is_dir()
        for profile in profiles:
            label=profile['name'];assert re.fullmatch('[a-z0-9-]+',label)
            hostwork=output/label
            request={'work':'/observations/'+label,'port':35554,'diagnostic':profile.get('diagnostic'),'diagnostic_only':True,'microprofile':profile.get('microprofile',False)}
            source='/app' if profile.get('baseline') or profile.get('use_image_source') else '/qualification'
            profile_image=profile.get('image',image)
            assert re.fullmatch(r'.+@sha256:[a-f0-9]{64}',profile_image), 'Profile image must be immutable'
            args=['docker','run','-i','--rm','--name',name,'--label',LABEL+'='+token,'--network','none','--memory','3g','--memory-swap','3g','--pids-limit','512','--device','intel.com/gpu=all','--mount','type=bind,src='+str(root)+',dst=/qualification,readonly','--mount','type=bind,src='+str(output)+',dst=/observations','--mount','type=bind,src='+str(Path(mediamtx).resolve())+',dst=/fixtures/mediamtx,readonly','--mount','type=volume,src='+model_volume+',dst=/models','-e','MODEL_CACHE=/models','-e','QR_CPU_MEDIAMTX=/fixtures/mediamtx','-e','QR_CPU_APP_ROOT='+source,profile_image,'python3','/qualification/tests/e2e/cpu_efficiency.py']
            log=output/(label+'.log')
            with log.open('w') as stream:
                process=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=stream,stderr=subprocess.STDOUT,text=True)
                process.stdin.write(json.dumps(request));process.stdin.close()
                deadline=time.monotonic()+240
                try:
                    while process.poll() is None:
                        assert time.monotonic()<deadline, 'Profile exceeded readiness/measurement budget'
                        assert available()>=2*GIB, 'Host RAM fell below safety floor'
                        time.sleep(2)
                    assert process.returncode==0, 'Profile failed: inspect synthetic log'
                finally:
                    if process.poll() is None:
                        command('docker','rm','-f',name)
                        process.wait(timeout=20)
            row=json.loads((hostwork/'result.json').read_text());row['image']=profile_image;result['profiles'][label]=row
            (output/'result.json').write_text(json.dumps(result,indent=2))
        if set(result['profiles']) == {'baseline','fixed','restored'}:
            import importlib.util
            spec=importlib.util.spec_from_file_location('qr_cpu_gate',root/'tests/e2e/cpu_efficiency.py')
            gate=importlib.util.module_from_spec(spec);spec.loader.exec_module(gate)
            baseline=result['profiles']['baseline'];fixed=result['profiles']['fixed'];restored=result['profiles']['restored']
            assert baseline['cpu_cores']>1 and restored['cpu_cores']>1, 'CPU regression did not reproduce on the unmodified image'
            assert baseline['runtime_source_sha256']==restored['runtime_source_sha256']
            assert baseline['runtime_source_sha256']['pipeline']!=fixed['runtime_source_sha256']['pipeline']
            for module,digest in fixed['runtime_source_sha256'].items():
                assert digest==hashlib.sha256((root/(module+'.py')).read_bytes()).hexdigest(), 'Packaged source mismatch: '+module
            result['comparison']=gate.compare(baseline,fixed)
            result['restored_comparison']=gate.compare(restored,fixed)
            result['baseline_regression_reproduced']=True
            result['status']='passed'
        else:
            result['status']='measured'
    except BaseException as error:
        result['error_type']=type(error).__name__
        result['error']=str(error)[:800]
        raise
    finally:
        try:
            remaining=command('docker','ps','-aq','--filter','label='+LABEL+'='+token).stdout.split()
            if remaining:command('docker','rm','-f',*remaining)
            if volume_created:
                info=json.loads(command('docker','volume','inspect',model_volume).stdout)[0]
                assert (info.get('Labels') or {}).get(LABEL)==token
                command('docker','volume','rm',model_volume)
            assert peers()==before, 'An unrelated container changed during qualification'
            result['unrelated_containers_unchanged']=True
            result['owned_resources_removed']=True
        finally:
            (output/'result.json').write_text(json.dumps(result,indent=2))
    return result
