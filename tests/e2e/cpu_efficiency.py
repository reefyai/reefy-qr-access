"""Synthetic CPU/accuracy/latency gate for the production 10 FPS loop.

Run in a disposable GPU-enabled container, with a fresh working directory.
Only the actuator is synthetic. RTSP, VAAPI, YOLO, QR decoding, the scheduler,
SQLite authorization and access logging use the application implementation.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import threading
import time

ROOT = Path(os.environ.get('QR_CPU_APP_ROOT', str(Path(__file__).resolve().parents[2])))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
TARGET_FPS = 10
SOURCE_FPS = 15
SECONDS = 60
MEDIAMTX_BINARY_SHA256 = 'b59ecfdaa4ad9aad2281fda1ed46a73eaa0f08fb0d6271a287e87506fd9df2e7'
TOKENS = ['synthetic-access-clear', 'synthetic-access-rotated', 'synthetic-access-small', 'synthetic-denied-token']


def percentile(values, q=.95):
    assert values, 'Missing latency samples'
    return sorted(values)[min(len(values)-1, math.ceil(q*len(values))-1)]


def validate(result, *, performance_budget=True):
    assert result['pipeline'] == 'igpu' and result['decode'] == 'vaapi', 'Accelerator fallback'
    assert result['execution_devices'] and all(str(d).startswith('GPU') for d in result['execution_devices'])
    assert result['target_fps'] == 10 and result['seconds'] >= 59.5
    assert 0 < result['fps'] <= 10.5
    if performance_budget:
        assert result['fps'] >= 9, '10 FPS scheduler throughput regressed'
    assert result['eligible_presentations'] >= 10
    assert result['missed_presentations'] == 0, 'A known QR presentation was missed'
    assert result['wrong_decodes'] == 0 and result['wrong_grants'] == 0
    assert result['valid_grants'] >= 7 and result['denied_presentations'] >= 2
    assert result['blank_presentations'] >= 7
    if performance_budget:
        assert result['presentation_latency_p95_ms'] <= 500
        assert result['processing_p95_ms'] <= 100
    assert result['owned_readers_stopped'] and result['synthetic_config_preserved']
    if performance_budget:
        assert result['cpu_cores'] <= 1.0, 'GPU pipeline exceeds one CPU core at 10 FPS'


def compare(before, after):
    validate(before, performance_budget=False)
    validate(after)
    assert after['cpu_cores'] <= before['cpu_cores']*.75, 'Less than 25 percent CPU saving'
    assert after['fps'] >= before['fps']*.98
    for field in ('presentation_latency_p95_ms', 'processing_p95_ms'):
        assert after[field] <= max(before[field]*1.15, before[field]+20), field+' regressed'
    assert after['eligible_presentations'] >= before['eligible_presentations']-1
    return {'cpu_saving_percent':100*(1-after['cpu_cores']/before['cpu_cores'])}


def fixture_frame(code, width=1280, height=720):
    import cv2
    import numpy as np
    import qrcode
    frame = np.full((height,width,3),220,np.uint8)
    if code % 2 == 0:
        index=code//2-1
        matrix=np.array(qrcode.make(TOKENS[index]).convert('RGB'))[:,:,::-1].copy()
        side=int(height*(.32 if index==2 else .52))
        matrix=cv2.resize(matrix,(side,side),interpolation=cv2.INTER_NEAREST)
        if index==1:
            matrix=cv2.warpAffine(matrix,cv2.getRotationMatrix2D((side/2,side/2),8,1),(side,side),borderValue=(255,255,255))
        if index==2:matrix=(matrix*.65+35).astype(np.uint8)
        y=(height-side)//2;x=(width-side)//2;frame[y:y+side,x:x+side]=matrix
    for bit in range(4):frame[8:24,8+bit*24:24+bit*24]=240 if code & (1<<bit) else 16
    return frame


def frame_code(frame):
    return sum((1<<bit) for bit in range(4) if float(frame[10:20,10+bit*24:20+bit*24].mean())>128)


def make_fixture(work):
    output=work/'presentations.mp4'
    command=['ffmpeg','-y','-hide_banner','-loglevel','error','-f','rawvideo','-pix_fmt','bgr24','-s','1280x720','-r',str(SOURCE_FPS),'-i','-','-an','-c:v','libx265','-preset','ultrafast','-threads','2','-x265-params','pools=2:bframes=0:keyint=15:min-keyint=15:scenecut=0:log-level=error','-movflags','+faststart',str(output)]
    process=subprocess.Popen(command,stdin=subprocess.PIPE)
    try:
        for code in range(1,9):
            frame=fixture_frame(code).tobytes()
            for _ in range(SOURCE_FPS*(3 if code%2==0 else 2)):process.stdin.write(frame)
        process.stdin.close();assert process.wait(timeout=60)==0
    finally:
        if process.poll() is None:process.kill();process.wait()
    return output


def decoder_pid():
    import psutil
    children=[p for p in psutil.Process().children()
              if p.name()=='ffmpeg' and '-hwaccel' in p.cmdline()]
    assert len(children)==1, 'Expected exactly one hardware decode child'
    return children[0].pid


def measure(work, port, *, diagnostic=None):
    # This directory is new and owned by the test, never an installed app's data.
    os.environ['QR_CONFIG_DIR']=str(work/'config')
    sys.path.insert(0,str(ROOT))
    # Cover Torch-first GPU discovery as well as library-initialized pools.
    import torch
    import qr_live as qr
    import pipeline
    import video_decode
    from multicam_decode import proc_cpu
    from web import db
    db.init_db()
    user=db.create_user('Synthetic benchmark','fixture@example.invalid','Invented address')
    for token in TOKENS[:3]:db.create_token_for_user(user,token)
    detector,actual=pipeline.build_detector('igpu','n')
    assert actual=='igpu', 'Requested GPU inference fell back'
    if diagnostic=='torch-one':
        import torch
        torch.set_num_threads(1)
    elif diagnostic=='opencv-one':
        import cv2
        cv2.setNumThreads(1)
    elif diagnostic is not None:raise ValueError('Unknown internal diagnostic policy')
    import torch
    compiled=detector._m.predictor.model.ov_compiled_model
    execution=list(compiled.get_property('EXECUTION_DEVICES'))
    original_reader=qr.CameraReader
    state={'entries':[],'current':None,'frames':[],'wrong_decodes':0,'wrong_grants':0,'grants':0,'started':None,'start_cpu':None,'start_child':None,'start_reaped':None,'child':None,'errors':[]}
    config={'doors':[{'name':'Synthetic door','tokens':TOKENS[:3]}]}
    config_path=work/'synthetic-config.json';config_path.write_text(json.dumps(config))
    config_hash=hashlib.sha256(config_path.read_bytes()).hexdigest()
    qr._running=True;qr._reload_event=None;qr._camera_readers=[]
    qr.VIDEO_DECODE_BACKEND='vaapi'
    warm_start=time.monotonic()

    def cpu():
        t=os.times();return t.user+t.system

    class Reader(original_reader):
        def get_frame(self):
            if state.get('active_processing') is not None:
                state['frames'][-1]['processing_ms']=1000*(time.perf_counter()-state.pop('active_processing'))
            frame,count,captured=super().get_frame()
            if frame is not None:
                code=frame_code(frame)
                if not 1<=code<=8:
                    assert state['started'] is None, 'Fixture marker lost during measurement'
                    return None,count,captured
                if state['current'] is None or code!=state['current']['code']:
                    entry={'code':code,'first':captured,'last':captured,'tokens':set(),'granted':False,'measured':state['started'] is not None}
                    state['current']=entry;state['entries'].append(entry)
                    if state['started'] is None and time.monotonic()-warm_start>=10 and code==1:
                        state['started']=time.monotonic();state['start_cpu']=cpu()
                        child=getattr(getattr(self,'_reader',None),'_proc',None)
                        # Production CameraReader keeps the decoder local; obtain
                        # its FFmpeg child from proc without changing its lifecycle.
                        state['child']=decoder_pid();state['start_child']=proc_cpu(state['child']);t=os.times();state['start_reaped']=t.children_user+t.children_system
                        entry['measured']=True
                state['current']['last']=captured
                if state['started'] is not None and time.monotonic()-state['started']>=SECONDS:qr._running=False
            return frame,count,captured

    class Detector:
        def detect(self,frame,**kwargs):
            before=time.perf_counter();result=detector.detect(frame,**kwargs)
            if state['started'] is not None:state['frames'].append({'detector_ms':1000*(time.perf_counter()-before),'processing_ms':None});state['active_processing']=before
            return result

    decode=qr.create_decoder()
    def observed_decode(crop):
        result=decode(crop)
        entry=state['current'];expected=TOKENS[entry['code']//2-1] if entry['code']%2==0 else None
        for token in result:
            if token!=expected:state['wrong_decodes']+=1
            entry['tokens'].add(token)
            if token==expected and 'decoded_at' not in entry:entry['decoded_at']=time.time()
        return result

    class Actuator:
        def open(self,token):
            entry=state['current']
            expected=TOKENS[entry['code']//2-1] if entry['code']%2==0 else None
            if token not in TOKENS[:3] or token!=expected:state['wrong_grants']+=1
            entry['granted']=True;entry.setdefault('granted_at',time.time());state['grants']+=1
            return True

    qr.CameraReader=Reader
    door=qr.DoorConfig('Synthetic door',f'rtsp://127.0.0.1:{port}/cam0',Actuator(),TOKENS[:3],open_seconds=10)
    deadline=threading.Timer(130,lambda:setattr(qr,'_running',False));deadline.start()
    try:
        qr.run_multi_door([door],Detector(),observed_decode,target_fps=TARGET_FPS)
        assert state['started'] is not None, 'Synthetic stream never reached the measured interval'
        end=time.monotonic()
        if state.get('active_processing') is not None:state['frames'][-1]['processing_ms']=1000*(time.perf_counter()-state.pop('active_processing'))
        end_cpu=cpu();t=os.times();end_child=proc_cpu(state['child'])+t.children_user+t.children_system-state['start_reaped']
    finally:
        deadline.cancel();qr._running=False
        for reader in qr._camera_readers:reader.stop()
        for reader in qr._camera_readers:reader.join(5)
        qr.CameraReader=original_reader
    assert state['started'] is not None, 'Measured interval never started'
    elapsed=end-state['started']
    entries=[e for e in state['entries'] if e['measured'] and e['last']-e['first']>=1]
    presentations=[e for e in entries if e['code']%2==0]
    latencies=[1000*(e.get('granted_at',e['decoded_at'])-e['first']) for e in presentations if 'decoded_at' in e]
    result={'pipeline':actual,'decode':video_decode.get_active(),'execution_devices':execution,'target_fps':TARGET_FPS,'seconds':elapsed,'fps':len(state['frames'])/elapsed,'cpu_cores':(end_cpu-state['start_cpu']+max(0,end_child-state['start_child']))/elapsed,'processing_p95_ms':percentile([r['processing_ms'] for r in state['frames']]),'presentation_latency_p95_ms':percentile(latencies),'eligible_presentations':len(presentations),'missed_presentations':sum(TOKENS[e['code']//2-1] not in e['tokens'] for e in presentations),'wrong_decodes':state['wrong_decodes'],'wrong_grants':state['wrong_grants'],'valid_grants':sum(e['granted'] for e in presentations if e['code']<8),'denied_presentations':sum(bool(e['tokens']) and not e['granted'] for e in presentations if e['code']==8),'blank_presentations':sum(e['code']%2==1 for e in entries),'torch_threads':torch.get_num_threads(),'runtime_source_sha256':{p.__name__:hashlib.sha256(Path(p.__file__).read_bytes()).hexdigest() for p in (pipeline,qr,video_decode)},'owned_readers_stopped':all(not r.is_alive() for r in qr._camera_readers),'synthetic_config_preserved':hashlib.sha256(config_path.read_bytes()).hexdigest()==config_hash and set(r['token'] for r in db.get_db().execute('SELECT token FROM tokens WHERE active=1'))==set(TOKENS[:3]),'audit_events':db.get_db().execute('SELECT count(*) FROM access_log').fetchone()[0]}
    assert result['audit_events']>=result['valid_grants']+result['denied_presentations'], 'Synthetic authorization/audit path did not run'
    db.get_db().close()
    return result


def run_profile(work, port, *, diagnostic=None):
    from multicam_decode import ensure_mediamtx,wait_for_paths
    work=Path(work);work.mkdir(parents=True,exist_ok=False)
    video=make_fixture(work)
    server_path=Path(os.environ['QR_CPU_MEDIAMTX']) if os.environ.get('QR_CPU_MEDIAMTX') else ensure_mediamtx(work)
    assert hashlib.sha256(server_path.read_bytes()).hexdigest()==MEDIAMTX_BINARY_SHA256, 'Synthetic relay binary drifted'
    config=work/'mediamtx.yml'
    config.write_text(f'rtspAddress: 127.0.0.1:{port}\nprotocols: [tcp]\nrtmp: no\nhls: no\nwebrtc: no\nsrt: no\npaths:\n  all_others:\n    source: publisher\n')
    relay_log=(work/'relay.log').open('w')
    publisher_log=(work/'publisher.log').open('w')
    server=subprocess.Popen([str(server_path),str(config)],cwd=work,stdout=relay_log,stderr=subprocess.STDOUT)
    time.sleep(1)
    publisher=subprocess.Popen(['ffmpeg','-hide_banner','-loglevel','error','-re','-stream_loop','-1','-i',str(video),'-c','copy','-f','rtsp','-rtsp_transport','tcp',f'rtsp://127.0.0.1:{port}/cam0'],stdout=publisher_log,stderr=subprocess.STDOUT)
    try:
        assert wait_for_paths(1,port)=={0}, 'Synthetic publisher not ready; inspect relay.log and publisher.log'
        old=Path.cwd();os.chdir(work)
        try:result=measure(work,port,diagnostic=diagnostic)
        finally:os.chdir(old)
    finally:
        publisher.terminate();server.terminate()
        for p in (publisher,server):
            try:p.wait(timeout=10)
            except subprocess.TimeoutExpired:p.kill();p.wait()
        relay_log.close();publisher_log.close()
    (work/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    return result


def microprofile():
    """Diagnostic only: isolate CPU pools before the full RTSP qualification."""
    sys.path.insert(0,str(ROOT))
    import cv2,torch,pipeline
    import qr_live as qr
    detector,actual=pipeline.build_detector('igpu','n');assert actual=='igpu'
    decode=qr.create_decoder();frame=fixture_frame(2)
    original_torch=torch.get_num_threads();original_cv=cv2.getNumThreads()
    rows={}
    try:
        for policy in ('baseline','torch-one','opencv-one','restored'):
            torch.set_num_threads(1 if policy=='torch-one' else original_torch)
            cv2.setNumThreads(1 if policy=='opencv-one' else original_cv)
            for _ in range(3):detector.detect(frame)
            start=time.monotonic();t=os.times();cpu=t.user+t.system;latencies=[];decoded=0
            for i in range(40):
                before=time.perf_counter();boxes=detector.detect(frame)
                tokens=[]
                for x1,y1,x2,y2,_ in boxes:tokens+=decode(frame[y1:y2,x1:x2])
                decoded+=TOKENS[0] in tokens
                latencies.append(1000*(time.perf_counter()-before))
                time.sleep(max(0,start+(i+1)/TARGET_FPS-time.monotonic()))
            elapsed=time.monotonic()-start;t=os.times()
            rows[policy]={'cpu_cores':(t.user+t.system-cpu)/elapsed,'fps':40/elapsed,'decoded_frames':decoded,'frames':40,'processing_p95_ms':percentile(latencies),'torch_threads':torch.get_num_threads(),'opencv_threads':cv2.getNumThreads()}
    finally:
        torch.set_num_threads(original_torch);cv2.setNumThreads(original_cv)
    return {'scope':'Thread-pool diagnostic only, not RTSP qualification','pipeline':actual,'profiles':rows}


if __name__=='__main__':
    # Internal fixture worker, controlled by the committed qualification runner.
    request=json.load(sys.stdin)
    if request.get('microprofile'):
        result=microprofile();work=Path(request['work']);work.mkdir(parents=True,exist_ok=False);(work/'result.json').write_text(json.dumps(result));print('RESULT_JSON '+json.dumps(result),flush=True);sys.exit(0)
    result=run_profile(request['work'],request['port'],diagnostic=request.get('diagnostic'))
    print('RESULT_JSON '+json.dumps(result),flush=True)
    validate(result,performance_budget=not request.get('diagnostic_only',False))
