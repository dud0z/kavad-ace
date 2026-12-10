# kavad-ui-feature(목업 빌드)의 UI·기능 코드를 kavad-antigen-platform(실제 빌드)으로 안전하게 이식한다.
# 시드 프로파일(seed/), Fixture(fixtures/), 스토리지(storage/), 환경변수(.env*), 문서(docs/)는 덮어쓰지 않는다.
param(
    [string]$SourceRoot = (Join-Path (Split-Path (Resolve-Path (Join-Path $PSScriptRoot '..')).Path -Parent) 'kavad-ui-feature'),
    [string]$TargetRoot = (Join-Path (Split-Path (Resolve-Path (Join-Path $PSScriptRoot '..')).Path -Parent) 'kavad-antigen-platform'),
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if (-not (Test-Path -LiteralPath $SourceRoot)) {
    throw "SourceRoot not found: $SourceRoot"
}
if (-not (Test-Path -LiteralPath $TargetRoot)) {
    throw "TargetRoot not found: $TargetRoot"
}

$sourceResolved = (Resolve-Path -LiteralPath $SourceRoot).Path.TrimEnd('\', '/')
$targetResolved = (Resolve-Path -LiteralPath $TargetRoot).Path.TrimEnd('\', '/')

if ($sourceResolved -ieq $targetResolved) {
    throw "SourceRoot and TargetRoot are identical: $sourceResolved"
}

$syncScopes = @(
    'antigravity/frontend',
    'antigravity/backend',
    'scripts',
    '.github'
)

$excludePattern = '(^|/)(node_modules|dist|\.vite|\.venv|__pycache__|\.pytest_cache|\.mypy_cache|\.ruff_cache|storage)(/|$)|^antigravity/backend/(fixtures|seed)(/|$)|(^|/)\.env(\.example)?$'

$changed = @()
$added = @()
$unchangedCount = 0

foreach ($scope in $syncScopes) {
    $srcDir = Join-Path $sourceResolved $scope
    if (-not (Test-Path -LiteralPath $srcDir)) { continue }

    $files = Get-ChildItem -LiteralPath $srcDir -Recurse -File -Force
    foreach ($file in $files) {
        $relPath = $file.FullName.Substring($sourceResolved.Length + 1).Replace('\', '/')
        if ($relPath -match $excludePattern) {
            continue
        }

        $destPath = Join-Path $targetResolved ($relPath.Replace('/', [IO.Path]::DirectorySeparatorChar))
        if (-not (Test-Path -LiteralPath $destPath)) {
            $added += [PSCustomObject]@{ Status = 'ADDED'; Path = $relPath; Src = $file.FullName; Dest = $destPath }
        } else {
            $srcHash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash
            $destHash = (Get-FileHash -LiteralPath $destPath -Algorithm SHA256).Hash
            if ($srcHash -cne $destHash) {
                $changed += [PSCustomObject]@{ Status = 'MODIFIED'; Path = $relPath; Src = $file.FullName; Dest = $destPath }
            } else {
                $unchangedCount++
            }
        }
    }
}

$pending = @($added) + @($changed)

Write-Output ('=== Codebase Sync Check ({0} -> {1}) ===' -f $sourceResolved, $targetResolved)
Write-Output ('Unchanged: {0} | Added: {1} | Modified: {2}' -f $unchangedCount, $added.Count, $changed.Count)
Write-Output 'Protected (excluded): antigravity/backend/seed/, antigravity/backend/fixtures/, storage/, .env*, docs/'

if ($pending.Count -eq 0) {
    Write-Output 'No code differences found (100% identical codebase).'
    exit 0
}

foreach ($item in $pending) {
    Write-Output ('[{0}] {1}' -f $item.Status, $item.Path)
    if (-not $DryRun) {
        $parent = Split-Path -Path $item.Dest -Parent
        if (-not (Test-Path -LiteralPath $parent)) {
            New-Item -ItemType Directory -Force -Path $parent | Out-Null
        }
        Copy-Item -LiteralPath $item.Src -Destination $item.Dest -Force
    }
}

if ($DryRun) {
    Write-Output '[DryRun] No files were modified. Run without -DryRun to apply changes.'
} else {
    Write-Output ('Sync completed: {0} file(s) updated in target project.' -f $pending.Count)
}
