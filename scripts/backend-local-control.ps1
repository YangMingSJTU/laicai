# The Python CLI owns private tickets, native handles and STOP checkpoints.
# This shell only admits its closed public protocol and never kills a process.
if ($PSVersionTable.PSVersion.Major -lt 7) { throw 'BACKEND_CONTROL_POWERSHELL_7_REQUIRED' }

function Stop-LaicaiControlCheck([string]$Code = 'BACKEND_CONTROL_UNCONFIRMED') {
    throw [InvalidOperationException]::new($Code)
}

function Assert-LaicaiControlKeys($Value, [string[]]$Keys) {
    if ($Value -isnot [Collections.IDictionary] -or $Value.Count -ne $Keys.Count) {
        Stop-LaicaiControlCheck
    }
    foreach ($key in $Keys) {
        if (-not (@($Value.Keys) -ccontains $key)) { Stop-LaicaiControlCheck }
    }
}

function Assert-LaicaiControlPrepared($Value, [string]$Contract = 'local-api-control-prepared/v2') {
    Assert-LaicaiControlKeys $Value @('contract', 'control_directory', 'launch_id', 'launch_sha256')
    if ($Value['contract'] -cne $Contract -or $Value['control_directory'] -isnot [string] -or
        -not [IO.Path]::IsPathFullyQualified($Value['control_directory']) -or
        $Value['control_directory'] -match '["\r\n\x00]' -or
        $Value['launch_id'] -isnot [string] -or
        $Value['launch_id'].Length -ne 32 -or
        $Value['launch_id'] -cnotmatch '^[0-9a-f]{32}$' -or
        $Value['launch_sha256'] -isnot [string] -or
        $Value['launch_sha256'].Length -ne 64 -or
        $Value['launch_sha256'] -cnotmatch '^[0-9a-f]{64}$') { Stop-LaicaiControlCheck }
}

function Assert-LaicaiControlNative($Native, [long]$ProcessId, [long]$CreatedAt, [string]$Image) {
    Assert-LaicaiControlKeys $Native @('pid', 'created_at_ticks', 'image', 'parent_pid')
    foreach ($key in @('pid', 'created_at_ticks', 'parent_pid')) {
        $number = $Native[$key]
        if (($number -isnot [int] -and $number -isnot [long] -and $number -isnot [decimal]) -or
            [decimal]$number -lt 0 -or [decimal]$number -gt [decimal][long]::MaxValue -or
            [decimal]::Truncate([decimal]$number) -ne [decimal]$number) { Stop-LaicaiControlCheck }
    }
    # GetProcessTimes uses the1601 FILETIME epoch; CIM DateTime ticks start in year1.
    $nativeTicks = [decimal]$Native['created_at_ticks'] + [decimal]504911232000000000
    if ([decimal]$Native['pid'] -le 0 -or [decimal]$Native['created_at_ticks'] -le 0 -or
        [decimal]$Native['pid'] -ne $ProcessId -or
        ($nativeTicks - ($nativeTicks % 10)) -ne ($CreatedAt - ($CreatedAt % 10)) -or
        $Native['image'] -isnot [string] -or
        -not [string]::Equals($Native['image'], $Image, [StringComparison]::OrdinalIgnoreCase)) {
        Stop-LaicaiControlCheck
    }
}

function Assert-LaicaiControlReady($Value, $Prepared, $Anchor, $Expected) {
    Assert-LaicaiControlKeys $Value @(
        'contract', 'control_directory', 'launch_id', 'launch_sha256', 'runtime', 'server', 'launcher'
    )
    Assert-LaicaiControlPrepared $Prepared
    if ($Value['contract'] -cne 'local-api-control-ready/v2') { Stop-LaicaiControlCheck }
    foreach ($key in @('control_directory', 'launch_id', 'launch_sha256')) {
        if ($Value[$key] -isnot [string] -or $Value[$key] -cne $Prepared[$key]) {
            Stop-LaicaiControlCheck
        }
    }
    Assert-LaicaiProcessAnchorPair $Anchor $Anchor
    Assert-LaicaiRuntime $Value['runtime'] $Expected
    Assert-LaicaiControlNative $Value['server'] $Anchor['listener_pid'] `
        $Anchor['listener_created_at'] $Anchor['listener_executable']
    Assert-LaicaiControlNative $Value['launcher'] $Anchor['root_pid'] `
        $Anchor['root_created_at'] $Anchor['root_executable']
    if ($Anchor['listener_pid'] -ne $Anchor['root_pid'] -and
        $Value['server']['parent_pid'] -ne $Value['launcher']['pid']) { Stop-LaicaiControlCheck }
}

function Assert-LaicaiControlProbe($Value, $Anchor, $Expected, $Prepared = $null) {
    Assert-LaicaiControlKeys $Value @(
        'contract', 'control_directory', 'launch_id', 'launch_sha256', 'runtime', 'server', 'launcher'
    )
    if ($null -eq $Prepared) {
        $Prepared = @{
            contract = 'local-api-control-prepared/v2'
            control_directory = $Value['control_directory']
            launch_id = $Value['launch_id']
            launch_sha256 = $Value['launch_sha256']
        }
    }
    Assert-LaicaiControlReady $Value $Prepared $Anchor $Expected
    return ,$Prepared
}

function Assert-LaicaiControlStopped($Value, $Prepared = $null) {
    Assert-LaicaiControlKeys $Value @(
        'contract', 'control_directory', 'launch_id', 'server_exit_code',
        'launcher_exit_code', 'result_sha256'
    )
    if ($Value['contract'] -cne 'local-api-control-stopped/v2' -or
        $Value['control_directory'] -isnot [string] -or
        -not [IO.Path]::IsPathFullyQualified($Value['control_directory']) -or
        $Value['launch_id'] -isnot [string] -or
        $Value['launch_id'].Length -ne 32 -or
        $Value['launch_id'] -cnotmatch '^[0-9a-f]{32}$' -or
        $Value['result_sha256'] -isnot [string] -or
        $Value['result_sha256'].Length -ne 64 -or
        $Value['result_sha256'] -cnotmatch '^[0-9a-f]{64}$') { Stop-LaicaiControlCheck }
    foreach ($key in @('server_exit_code', 'launcher_exit_code')) {
        if (($Value[$key] -isnot [int] -and $Value[$key] -isnot [long] -and
             $Value[$key] -isnot [decimal]) -or [decimal]$Value[$key] -ne 0) {
            Stop-LaicaiControlCheck
        }
    }
    if ($null -ne $Prepared) {
        Assert-LaicaiControlPrepared $Prepared
        foreach ($key in @('control_directory', 'launch_id')) {
            if ($Value[$key] -cne $Prepared[$key]) { Stop-LaicaiControlCheck }
        }
    }
}

function Invoke-LaicaiControlCommand(
    [string]$Python, [string]$Backend, [string[]]$Arguments,
    [ValidateRange(0.001, 30.0)][double]$TimeoutSeconds = 3,
    [switch]$AllowNotReady
) {
    $process = $stdout = $stderr = $bytes = $null
    try {
        $info = [Diagnostics.ProcessStartInfo]::new()
        $info.FileName = $Python
        $info.WorkingDirectory = $Backend
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.RedirectStandardOutput = $true
        $info.RedirectStandardError = $true
        foreach ($argument in @('-m', 'laicai.local_control') + $Arguments) {
            $info.ArgumentList.Add($argument)
        }
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $process = [Diagnostics.Process]::Start($info)
        $null = $process.SafeHandle
        $stdout = $process.StandardOutput.BaseStream
        $stderr = $process.StandardError.BaseStream
        $bytes = [IO.MemoryStream]::new()
        $outBuffer = [byte[]]::new(4096)
        $errBuffer = [byte[]]::new(128)
        $errorBytes = [IO.MemoryStream]::new()
        try {
            $outDone = $errDone = $complete = $false
            $outTask = $stdout.ReadAsync($outBuffer, 0, $outBuffer.Length)
            $errTask = $stderr.ReadAsync($errBuffer, 0, $errBuffer.Length)
            while ($clock.Elapsed.TotalSeconds -lt $TimeoutSeconds) {
                if (-not $outDone -and $outTask.IsCompleted) {
                    $count = $outTask.GetAwaiter().GetResult()
                    if ($count -eq 0) { $outDone = $true }
                    else {
                        if ($bytes.Length + $count -gt 16384) { Stop-LaicaiControlCheck }
                        $bytes.Write($outBuffer, 0, $count)
                        $outTask = $stdout.ReadAsync($outBuffer, 0, $outBuffer.Length)
                    }
                }
                if (-not $errDone -and $errTask.IsCompleted) {
                    $count = $errTask.GetAwaiter().GetResult()
                    if ($count -eq 0) { $errDone = $true }
                    else {
                        if ($errorBytes.Length + $count -gt 128) { Stop-LaicaiControlCheck }
                        $errorBytes.Write($errBuffer, 0, $count)
                        $errTask = $stderr.ReadAsync($errBuffer, 0, $errBuffer.Length)
                    }
                }
                $process.Refresh()
                if ($process.HasExited -and $outDone -and $errDone) { $complete = $true; break }
                [Threading.Thread]::Sleep(5)
            }
            if (-not $complete) { Stop-LaicaiControlCheck }
            $encoding = [Text.UTF8Encoding]::new($false, $true)
            $errorText = $encoding.GetString($errorBytes.ToArray())
            if ($process.ExitCode -eq 3 -and $AllowNotReady -and $bytes.Length -eq 0 -and
                $errorText -cin @("LOCAL_API_CONTROL_NOT_READY`n", "LOCAL_API_CONTROL_NOT_READY`r`n")) {
                return $null
            }
            if ($process.ExitCode -ne 0 -or $errorBytes.Length -ne 0) { Stop-LaicaiControlCheck }
            return ,(ConvertFrom-LaicaiRuntimeJson ($encoding.GetString($bytes.ToArray())))
        } finally { $errorBytes.Dispose() }
    } catch {
        Stop-LaicaiControlCheck
    } finally {
        # Timeout is unknown: closing our wrappers must never terminate the CLI or API.
        foreach ($resource in @($stdout, $stderr, $bytes, $process)) {
            if ($null -ne $resource) { $resource.Dispose() }
        }
    }
}
