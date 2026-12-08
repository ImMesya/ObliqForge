"""Real SDK/MCP integrity call against the production worker; metadata only."""
import argparse
import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
from pathlib import Path
import sys
import time
import uuid

from jsonschema import Draft202012Validator
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parents[1]


async def main(a):
    a.output.mkdir(parents=True, exist_ok=False)
    schema = json.loads((ROOT / 'api/v1.schema.json').read_text())
    report = {'state': 'running', 'scope': 'Official SDK against real local worker; not installed Codex; no images/geometry disclosed',
              'calls': [], 'cases': [], 'bridge_sha256': hashlib.sha256((ROOT / 'src/mcp/bridge.py').read_bytes()).hexdigest()}

    def save():
        (a.output / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')

    @asynccontextmanager
    async def session():
        server = StdioServerParameters(command=sys.executable, args=['-I', str(ROOT / 'src/mcp/bridge.py'), '--runtime', str(a.runtime)])
        with (a.output / ('bridge-' + str(uuid.uuid4()) + '.stderr.log')).open('w', encoding='utf-8') as err:
            async with stdio_client(server, errlog=err) as (read, write):
                async with ClientSession(read, write, read_timeout_seconds=60) as client:
                    await client.initialize()
                    yield client

    async def call(client, method, params):
        result = await client.call_tool(method, params)
        assert not result.is_error, result
        assert all(c.type == 'text' for c in result.content)
        value = result.structured_content['result']
        # Retain the actual DTO even if contract validation fails.
        report['calls'].append({'method': method, 'params': params, 'result': value})
        save()
        envelope = {'jsonrpc': '2.0', 'id': 'local-test', 'result': value}
        definition = schema['x-methods'][method]['response']['$ref']
        Draft202012Validator({'$ref': definition, '$defs': schema['$defs']}).validate(envelope)
        return value

    try:
        params = {'project_id': a.project_id, 'artifact_id': a.artifact_id, 'idempotency_key': 'mcp-integrity-' + str(uuid.uuid4())}
        async with session() as client:
            tools = (await client.list_tools()).tools
            assert 'verify_artifact' in [t.name for t in tools]
            report['tool_count'] = len(tools)
            invalid = await client.call_tool('verify_artifact', {**params, 'shell': 'not permitted'})
            assert invalid.is_error
            accepted = await call(client, 'verify_artifact', params)
            assert accepted['state'] == 'queued'
            report['cases'].append({'name': 'typed tool rejects unknown key and queues actual integrity job', 'state': 'passed'})
        async with session() as client:
            repeated = await call(client, 'verify_artifact', params)
            assert accepted == repeated
            deadline = time.monotonic() + 180
            while True:
                status = await call(client, 'job_status', {'project_id': a.project_id, 'job_id': accepted['job_id']})
                if status['state'] not in ('queued', 'running', 'cancel_requested'):
                    break
                assert time.monotonic() < deadline
                await asyncio.sleep(1)
            assert status['state'] == 'succeeded'
            integrity = status['result']['integrity']
            assert integrity['state'] == 'passed' and integrity['effective_usability'] is True
            assert integrity['manifest']['expected_sha256'] == integrity['manifest']['actual_sha256']
            assert len(integrity['checked_files']) > 3
            info = await call(client, 'artifact_info', {'project_id': a.project_id, 'artifact_id': a.artifact_id})
            assert info['effective_usability'] is True
            await call(client, 'list_artifacts', {'project_id': a.project_id, 'limit': 100})
            report['cases'].append({'name': 'real current full inventory, repeat key and new client status', 'state': 'passed'})
        report.update(state='passed', artifact_id=a.artifact_id, job_id=accepted['job_id'], integrity=integrity)
    except Exception as error:
        report.update(state='failed', error=repr(error))
        raise
    finally:
        save()
        print(a.output / 'report.json', flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    for name in ('runtime', 'output'):
        p.add_argument('--' + name, type=Path, required=True)
    for name in ('project-id', 'artifact-id'):
        p.add_argument('--' + name, required=True)
    asyncio.run(main(p.parse_args()))
