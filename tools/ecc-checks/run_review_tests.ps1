param(
    [string[]]$TestPaths = @('tests'),
    [string[]]$PytestArguments = @('-q', '-m', 'not live_eval', '-p', 'no:cacheprovider', '--tb=short')
)

$ErrorActionPreference = 'Stop'
$taskProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$taskDependencies = Join-Path $PSScriptRoot '.venv/Lib/site-packages'
$taskDockerArguments = @(
    'run', '--rm', '--network', 'none', '--read-only',
    '--security-opt', 'no-new-privileges:true', '--cap-drop', 'ALL',
    '--cap-add', 'CHOWN', '--cap-add', 'DAC_OVERRIDE', '--cap-add', 'SETGID',
    '--cap-add', 'SETUID', '--cap-add', 'KILL',
    '--pids-limit', '64', '--memory', '2g', '--cpus', '2',
    '--tmpfs', '/tmp:rw,exec,nosuid,size=768m',
    '-v', "${taskProjectRoot}:/app:ro", '-w', '/app'
)
foreach ($taskPackage in @('pytest', '_pytest', 'pluggy', 'iniconfig', 'packaging',
                          'httpx', 'httpcore', 'h11', 'certifi', 'idna')) {
    $taskPackagePath = Join-Path $taskDependencies $taskPackage
    if (-not (Test-Path -LiteralPath $taskPackagePath)) {
        throw "Missing test dependency: $taskPackagePath"
    }
    $taskDockerArguments += @('-v', "${taskPackagePath}:/testdeps/${taskPackage}:ro")
}
$taskDockerArguments += @(
    '-v', "${taskDependencies}/py.py:/testdeps/py.py:ro",
    '-e', 'PYTHONPATH=/testdeps:/app', '-e', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD=1',
    '-e', 'PYTHONDONTWRITEBYTECODE=1', '-e', 'LLM_ENABLED=0',
    '-e', 'SESSION_DB_PATH=/tmp/review-sessions.sqlite3',
    '-e', 'BENCHMARK_SPOOL_DIR=/tmp/review-spool',
    '-e', 'BENCHMARK_SANDBOX_UID=10002', '-e', 'BENCHMARK_SANDBOX_GID=10002',
    '--entrypoint', 'python', 'hpc-kernel-analyzer-benchmark-runner', '-m', 'pytest'
)
$taskDockerArguments += $TestPaths
$taskDockerArguments += $PytestArguments
& docker @taskDockerArguments
exit $LASTEXITCODE
