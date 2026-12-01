# MCP Python stdio lifecycle audit

The CLI runs one fixed diagnostic in a bundled synthetic fixture over
standard input and output. It reports success, timeout, disconnection, or
a controlled error in one JSON object. The cleanup record includes the
fixture PID and whether the process was reaped. Recovery termination yields
an error outcome.

## Set up on Windows

Use PowerShell, Git, Python 3.11 or 3.12, and uv. Obtain a checkout of the public
[MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) at
`d7845c073a2b9ba5ab2817ecf93d3e45ef24cd14`. Then run these commands from
this study directory, substituting the checkout path you chose.

```powershell
.\setup.ps1 -SdkCheckout 'path\to\python-sdk'
.\.venv\Scripts\python.exe -B audit.py --scenario success
.\.venv\Scripts\python.exe -B audit.py --scenario slow --deadline 0.5
New-Item -ItemType Directory -Force .test-tmp | Out-Null
.\.venv\Scripts\python.exe -B -m pytest -q
```

Setup verifies the SDK snapshot against the exact Git objects, then provisions
the frozen dependency lock. The pinned SDK is a development snapshot. The
`2.3.1.dev17` build override supplies package metadata for the archive.
Cold provisioning may fetch public packages. The fixture and checks use
local stdio and synthetic data. Test processes use a Python socket guard
with loopback allowed for Windows asyncio.

`--scenario` also accepts `disconnect` and `exception`. `--deadline` allows
a finite number of seconds from 0.01 to 5, starting when the fixture reports
that the diagnostic has begun. Startup and dispatch have separate bounds.
The tests check the outcome, bounded diagnostic text, and observed fixture
cleanup. They also verify that the cleanup check catches an intentional
change to a disposable copy of the fixture runner.

The upstream SDK and bundled types use the MIT terms reproduced in
[LICENSE-MCP-SDK.txt](LICENSE-MCP-SDK.txt). This study uses their public APIs.
