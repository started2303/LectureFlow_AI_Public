"""Sample actual machine/worker resources without running any model."""
import json
import os
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager
from app import storage


def awake_time():
    if os.name!='nt':return None
    import ctypes
    value=ctypes.c_ulonglong()
    try:
        if ctypes.windll.kernel32.QueryUnbiasedInterruptTime(ctypes.byref(value)):
            return value.value/10_000_000
    except (AttributeError,OSError):pass
    return None


def summarize(samples):
    stages={}
    fields=['system_cpu_percent','process_cpu_percent_of_one_core','system_ram_used_mb',
        'system_ram_available_mb','worker_rss_mb','ollama_rss_mb','gpu_utilization_percent','vram_used_mb']
    for row in samples:
        stage=stages.setdefault(row['stage'],dict(samples=0,metrics={}))
        stage['samples']+=1
        for key in fields:
            if isinstance(row.get(key),(float,int)):
                stage['metrics'].setdefault(key,[]).append(row[key])
    for stage in stages.values():
        for key,values in stage['metrics'].items():
            stage['metrics'][key]=dict(mean=round(sum(values)/len(values),2),max=round(max(values),2),min=round(min(values),2))
    return stages


class Monitor:
    def __init__(self,job_id,interval=5):
        self.job_id=job_id;self.interval=interval;self.stop=threading.Event()
        self.started=time.perf_counter();self.wall_started=time.time();self.awake_started=awake_time()
        self.samples=[];self.errors=[];self.processes={}
        self.gpu=shutil.which('nvidia-smi')
        self.thread=threading.Thread(target=self.run,daemon=True,name='resource-profile')

    def sample(self):
        import psutil
        memory=psutil.virtual_memory()
        row=dict(at=time.time(),elapsed=round(time.perf_counter()-self.started,3),
            stage=(storage.get(self.job_id) or {}).get('stage','unknown'),
            system_cpu_percent=psutil.cpu_percent(),system_ram_used_mb=round(memory.used/2**20,1),
            system_ram_available_mb=round(memory.available/2**20,1),worker_rss_mb=0.,ollama_rss_mb=0.,
            process_cpu_percent_of_one_core=0.)
        owned={p.pid for p in psutil.Process().children(recursive=True)}|{os.getpid()}
        for process in psutil.process_iter(['pid','name']):
            own=process.pid in owned
            ollama=any(part in (process.info['name'] or '').casefold() for part in ('ollama','llama-server'))
            if not own and not ollama:continue
            try:
                tracked=self.processes.setdefault(process.pid,process)
                row['worker_rss_mb' if own else 'ollama_rss_mb']+=tracked.memory_info().rss/2**20
                row['process_cpu_percent_of_one_core']+=tracked.cpu_percent()
            except (psutil.NoSuchProcess,psutil.AccessDenied):continue
        if self.gpu:
            try:
                result=subprocess.run([self.gpu,'--query-gpu=utilization.gpu,memory.used,memory.total',
                    '--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=3,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                if result.returncode==0:
                    fields=[float(v.strip()) for v in result.stdout.splitlines()[0].split(',')]
                    row.update(gpu_utilization_percent=fields[0],vram_used_mb=fields[1],vram_total_mb=fields[2])
            except (ValueError,IndexError,subprocess.SubprocessError,OSError):pass
        return row

    def run(self):
        directory=storage.folder(self.job_id)
        while not self.stop.is_set():
            try:
                row=self.sample();self.samples.append(row)
                with (directory/'resource-samples.jsonl').open('a',encoding='utf-8') as handle:
                    handle.write(json.dumps(dict(run_started=self.wall_started,**row))+'\n')
            except Exception as exc:
                self.errors.append(type(exc).__name__)
            self.stop.wait(self.interval)

    def finish(self):
        self.stop.set();self.thread.join(timeout=6)
        elapsed=time.perf_counter()-self.started;awake=awake_time()
        report=dict(started_at=self.wall_started,elapsed_perf_seconds=round(elapsed,3),
            sample_interval_seconds=self.interval,stages=summarize(self.samples),sampling_errors=self.errors,
            limitation='Sampled resource maxima, not guaranteed hardware peaks. RSS may include shared pages. Ollama is a shared local service. End-to-end timing includes startup, model loading and QA; suspension is not subtracted.')
        if awake is not None and self.awake_started is not None:
            report['computer_awake_seconds']=round(awake-self.awake_started,3)
            report['possible_suspend_seconds']=round(max(0,elapsed-(awake-self.awake_started)),3)
        storage.write_json(storage.folder(self.job_id)/'resource-profile.json',report)
        return report


@contextmanager
def monitor(job_id):
    sampler=Monitor(job_id);sampler.thread.start()
    try:yield sampler
    finally:
        try:sampler.finish()
        except OSError:pass  # Diagnostics must not destroy an accepted result.
