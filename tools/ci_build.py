"""Retry only transient build transport failures, retaining the same builder/cache."""
from __future__ import annotations
import subprocess
import sys
import time

TRANSIENT = ('tls: bad record mac', 'tls handshake timeout', 'unexpected eof',
             'connection reset by peer', 'temporary failure in name resolution',
             'i/o timeout', 'connection timed out')


def build(arguments, *, runner=subprocess.run, sleep=time.sleep):
    for attempt in range(1,5):
        result=runner(['docker','buildx','build',*arguments],stdout=subprocess.PIPE,
                      stderr=subprocess.STDOUT,text=True)
        print(result.stdout or '',end='',flush=True)
        if result.returncode==0:return 0
        if attempt==4 or not any(token in (result.stdout or '').lower() for token in TRANSIENT):
            return result.returncode
        print(f'Transient build transport failure; retrying with the same cache ({attempt}/4).',flush=True)
        sleep(2**attempt)
    raise AssertionError('Unreachable')


if __name__=='__main__':sys.exit(build(sys.argv[1:]))
