"""Read-only search of original v5 seed42 output directories for saved checkpoints."""
import json
from manage_structure_supplement import ROOT,connect,command,PYTHON


if __name__=='__main__':
    code='''import json
from pathlib import Path
r={}
for root in [Path('/root/ConsDagV5'),Path('/root/ConsDagV6Frozen')]:
 for size in ['0.6B','4B']:
  p=root/'outputs/e1'/('Qwen3-'+size+'-v5-seed42')
  r[str(p)]=dict(exists=p.exists(),adapters=[],metadata=[],checkpoint_directories=[])
  if p.exists():
   r[str(p)]['adapters']=[dict(path=str(x),bytes=x.stat().st_size) for x in p.rglob('adapter_model.safetensors')]
   r[str(p)]['metadata']=[str(x) for x in p.rglob('*.json') if any(t in x.name for t in ['trainer','train','state','metric','config'])]
   r[str(p)]['checkpoint_directories']=[str(x) for x in p.rglob('*') if x.is_dir() and any(t in x.name.lower() for t in ['checkpoint','epoch','step'])]
print(json.dumps(r))
'''
    with connect() as client:value=json.loads(command(client,[PYTHON,'-c',code]))
    out=ROOT/'outputs/environment_alignment_20261129_v1/server_early_sft_asset_inventory.json'
    out.write_text(json.dumps(value,indent=2),encoding='utf8')
    print(json.dumps(value,indent=2))
