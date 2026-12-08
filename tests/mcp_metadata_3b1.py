"""Lossless bounded metadata encoding on the actual full LOD receipt and byte edges."""
import argparse,importlib.util,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('bridge',ROOT/'src/mcp/bridge.py');bridge=importlib.util.module_from_spec(spec);spec.loader.exec_module(bridge)
p=argparse.ArgumentParser();p.add_argument('--artifact',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
a.output.mkdir(parents=True,exist_ok=False);report={'state':'running'}
try:
    artifact=json.loads(a.artifact.read_text());envelope={'api_version':1,'result':artifact}
    encoded=bridge.metadata_text(envelope);assert json.loads(encoded)==envelope
    old_bytes=len(json.dumps(envelope).encode());new_bytes=len(encoded.encode());assert old_bytes>bridge.MAX_METADATA>=new_bytes
    prefix={'value':''};overhead=len(bridge.metadata_text(prefix).encode())
    exact={'value':'x'*(bridge.MAX_METADATA-overhead)};assert len(bridge.metadata_text(exact).encode())==bridge.MAX_METADATA
    def reject(value):
        try:bridge.metadata_text(value)
        except bridge.BridgeError as e:assert e.code=='RESPONSE_LIMIT';return
        raise AssertionError('Oversized metadata accepted')
    reject({'value':exact['value']+'x'});reject({'value':'я'*(bridge.MAX_METADATA//2)})
    report.update(state='passed',limit_unchanged=bridge.MAX_METADATA,original_formatted_bytes=old_bytes,compact_utf8_bytes=new_bytes,all_fields_preserved=True,exact_boundary_accepted=True,oversized_ascii_and_utf8_rejected=True)
except Exception as error:report.update(state='failed',error=repr(error));raise
finally:(a.output/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(a.output/'report.json')
