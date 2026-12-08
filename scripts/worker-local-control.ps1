# Independent Worker protocol; no API ticket, listener or runtime is Worker proof.
if ($PSVersionTable.PSVersion.Major -lt 7) { throw 'WORKER_CONTROL_POWERSHELL_7_REQUIRED' }

function Stop-LaicaiWorkerControlCheck {
    throw [InvalidOperationException]::new('WORKER_CONTROL_UNCONFIRMED')
}

function ConvertFrom-LaicaiWorkerJsonElement($Element) {
    switch ($Element.ValueKind.ToString()) {
        'Object' {
            $value = [Collections.Generic.Dictionary[string, object]]::new([StringComparer]::Ordinal)
            foreach ($property in $Element.EnumerateObject()) {
                if ($value.ContainsKey($property.Name)) { Stop-LaicaiWorkerControlCheck }
                $value.Add($property.Name, (ConvertFrom-LaicaiWorkerJsonElement $property.Value))
            }
            return ,$value
        }
        'Array' {
            return ,@($Element.EnumerateArray() | ForEach-Object { ConvertFrom-LaicaiWorkerJsonElement $_ })
        }
        'String' { return $Element.GetString() }
        'Number' {
            $number = [long]0
            if (-not $Element.TryGetInt64([ref]$number)) { Stop-LaicaiWorkerControlCheck }
            return $number
        }
        'True' { return $true }
        'False' { return $false }
        'Null' { return $null }
        default { Stop-LaicaiWorkerControlCheck }
    }
}

function ConvertFrom-LaicaiWorkerJson([string]$Json) {
    $document = $null
    try {
        if ([string]::IsNullOrEmpty($Json) -or [Text.Encoding]::UTF8.GetByteCount($Json) -gt 16384) {
            Stop-LaicaiWorkerControlCheck
        }
        $options = [Text.Json.JsonDocumentOptions]::new()
        $options.MaxDepth = 16
        $document = [Text.Json.JsonDocument]::Parse($Json, $options)
        if ($document.RootElement.ValueKind -ne [Text.Json.JsonValueKind]::Object) {
            Stop-LaicaiWorkerControlCheck
        }
        return ,(ConvertFrom-LaicaiWorkerJsonElement $document.RootElement)
    } catch { Stop-LaicaiWorkerControlCheck }
    finally { if ($null -ne $document) { $document.Dispose() } }
}

function Assert-LaicaiWorkerKeys($Value, [string[]]$Keys) {
    if ($Value -isnot [Collections.IDictionary] -or $Value.Count -ne $Keys.Count) {
        Stop-LaicaiWorkerControlCheck
    }
    foreach ($key in $Keys) {
        if (-not (@($Value.Keys) -ccontains $key)) { Stop-LaicaiWorkerControlCheck }
    }
}

function Assert-LaicaiWorkerDirectory($Value) {
    if ($Value -isnot [string] -or $Value.Length -gt 4096 -or
        -not [IO.Path]::IsPathFullyQualified($Value) -or
        $Value -match '["\x00-\x1f]' -or $Value.EndsWith('\') -or $Value.EndsWith('/')) {
        Stop-LaicaiWorkerControlCheck
    }
}

function Assert-LaicaiWorkerHash($Value) {
    if ($Value -isnot [string] -or $Value -cnotmatch '\A[0-9a-f]{64}\z') {
        Stop-LaicaiWorkerControlCheck
    }
}

function Assert-LaicaiWorkerInteger($Value, [long]$Minimum = 1) {
    if (($Value -isnot [int] -and $Value -isnot [long]) -or $Value -lt $Minimum) {
        Stop-LaicaiWorkerControlCheck
    }
}

function Assert-LaicaiWorkerUuid($Value) {
    $identifier = [Guid]::Empty
    if ($Value -isnot [string] -or -not [Guid]::TryParse($Value, [ref]$identifier) -or
        $identifier.ToString('D') -cne $Value) { Stop-LaicaiWorkerControlCheck }
}

function Assert-LaicaiWorkerPrepared($Value) {
    Assert-LaicaiWorkerKeys $Value @('contract', 'control_directory', 'launch_id', 'launch_sha256')
    if ($Value['contract'] -cne 'local-worker-control-prepared/v1' -or
        $Value['launch_id'] -isnot [string] -or
        $Value['launch_id'] -cnotmatch '\A[0-9a-f]{32}\z') { Stop-LaicaiWorkerControlCheck }
    Assert-LaicaiWorkerDirectory $Value['control_directory']
    Assert-LaicaiWorkerHash $Value['launch_sha256']
}

function Assert-LaicaiWorkerIdentity($Value, [bool]$ResearchOnly) {
    Assert-LaicaiWorkerKeys $Value @(
        'contract', 'scope', 'schema_revision', 'source_fingerprint',
        'database_target_fingerprint', 'worker_instance_id', 'started_at', 'research_only'
    )
    $started = [DateTimeOffset]::MinValue
    if ($Value['contract'] -cne 'local-worker-identity/v1' -or
        $Value['scope'] -cne 'worker_process' -or
        $Value['schema_revision'] -cne '0051_intraday_monitor' -or
        $Value['research_only'] -isnot [bool] -or $Value['research_only'] -ne $ResearchOnly -or
        $Value['started_at'] -isnot [string] -or
        $Value['started_at'] -cnotmatch '\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)\z' -or
        -not [DateTimeOffset]::TryParse(
            $Value['started_at'], [Globalization.CultureInfo]::InvariantCulture,
            [Globalization.DateTimeStyles]::None, [ref]$started
        ) -or $started.Offset -ne [TimeSpan]::Zero) { Stop-LaicaiWorkerControlCheck }
    Assert-LaicaiWorkerHash $Value['source_fingerprint']
    Assert-LaicaiWorkerHash $Value['database_target_fingerprint']
    Assert-LaicaiWorkerUuid $Value['worker_instance_id']
}

function Assert-LaicaiWorkerNative($Value) {
    Assert-LaicaiWorkerKeys $Value @('pid', 'created_at_ticks', 'image', 'parent_pid')
    Assert-LaicaiWorkerInteger $Value['pid']
    Assert-LaicaiWorkerInteger $Value['created_at_ticks']
    Assert-LaicaiWorkerInteger $Value['parent_pid'] 0
    if ($Value['image'] -isnot [string] -or -not [IO.Path]::IsPathFullyQualified($Value['image']) -or
        $Value['image'] -match '["\x00-\x1f]') { Stop-LaicaiWorkerControlCheck }
}

function Assert-LaicaiWorkerNativeSnapshot($Native, $Snapshot) {
    Assert-LaicaiWorkerNative $Native
    if ($null -eq $Snapshot -or $Snapshot.CreationDate -isnot [DateTime] -or
        $Native['pid'] -ne $Snapshot.ProcessId -or $Native['parent_pid'] -ne $Snapshot.ParentProcessId -or
        -not [string]::Equals($Native['image'], $Snapshot.ExecutablePath, [StringComparison]::OrdinalIgnoreCase) -or
        $Snapshot.CommandLine -cnotmatch '\A(?:"[^"]+"|[^\s"]+)\s+-m\s+laicai\.worker(?=\s|\z)') {
        Stop-LaicaiWorkerControlCheck
    }
    # Native FILETIME starts in1601; CIM/.NET DateTime ticks start in year1.
    $nativeTicks = [decimal]$Native['created_at_ticks'] + [decimal]504911232000000000
    $captured = $Snapshot.CreationDate.ToUniversalTime().Ticks
    if (($nativeTicks - ($nativeTicks % 10)) -ne ($captured - ($captured % 10))) {
        Stop-LaicaiWorkerControlCheck
    }
}

function Assert-LaicaiWorkerLauncher($Snapshot, $Held, [string]$Python) {
    if ($null -eq $Snapshot -or $null -eq $Held -or $Snapshot.CreationDate -isnot [DateTime] -or
        $Held.StartTime -isnot [DateTime] -or $Held.Id -ne $Snapshot.ProcessId -or
        -not [string]::Equals($Snapshot.ExecutablePath, $Python, [StringComparison]::OrdinalIgnoreCase)) {
        Stop-LaicaiWorkerControlCheck
    }
    $captured = $Snapshot.CreationDate.ToUniversalTime().Ticks
    $actual = $Held.StartTime.ToUniversalTime().Ticks
    if (($captured - ($captured % 10)) -ne ($actual - ($actual % 10))) { Stop-LaicaiWorkerControlCheck }
}

function Assert-LaicaiWorkerReady($Value, $Prepared, $WorkerSnapshot, $LauncherSnapshot, [bool]$ResearchOnly) {
    Assert-LaicaiWorkerKeys $Value @(
        'contract', 'control_directory', 'launch_id', 'launch_sha256', 'identity',
        'worker', 'launcher', 'presence', 'consumer'
    )
    Assert-LaicaiWorkerPrepared $Prepared
    if ($Value['contract'] -cne 'local-worker-control-ready/v1') { Stop-LaicaiWorkerControlCheck }
    foreach ($key in @('control_directory', 'launch_id', 'launch_sha256')) {
        if ($Value[$key] -isnot [string] -or $Value[$key] -cne $Prepared[$key]) { Stop-LaicaiWorkerControlCheck }
    }
    Assert-LaicaiWorkerIdentity $Value['identity'] $ResearchOnly
    Assert-LaicaiWorkerNativeSnapshot $Value['worker'] $WorkerSnapshot
    Assert-LaicaiWorkerNativeSnapshot $Value['launcher'] $LauncherSnapshot
    if ($Value['worker']['pid'] -eq $Value['launcher']['pid']) {
        foreach ($key in @('created_at_ticks', 'image', 'parent_pid')) {
            if ($Value['worker'][$key] -cne $Value['launcher'][$key]) { Stop-LaicaiWorkerControlCheck }
        }
    } elseif ($Value['worker']['parent_pid'] -ne $Value['launcher']['pid'] -or
        $Value['worker']['created_at_ticks'] -lt $Value['launcher']['created_at_ticks']) {
        Stop-LaicaiWorkerControlCheck
    }
    Assert-LaicaiWorkerKeys $Value['presence'] @('instance_id', 'database', 'backend_pid')
    Assert-LaicaiWorkerInteger $Value['presence']['backend_pid']
    if ($Value['presence']['instance_id'] -cne $Value['identity']['worker_instance_id'] -or
        $Value['presence']['database'] -isnot [string] -or
        [string]::IsNullOrEmpty($Value['presence']['database']) -or
        $Value['presence']['database'].Length -gt 63 -or
        $Value['presence']['database'] -match '[\x00-\x1f]') { Stop-LaicaiWorkerControlCheck }
    Assert-LaicaiWorkerKeys $Value['consumer'] @('worker_id', 'queues', 'concurrency', 'wait')
    Assert-LaicaiWorkerInteger $Value['consumer']['worker_id']
    Assert-LaicaiWorkerInteger $Value['consumer']['concurrency']
    $queues = if ($ResearchOnly) { @('platform', 'research') } else { @('platform', 'research', 'simulation') }
    if ($Value['consumer']['concurrency'] -ne 1 -or $Value['consumer']['wait'] -isnot [bool] -or
        -not $Value['consumer']['wait'] -or $Value['consumer']['queues'] -isnot [Array] -or
        $Value['consumer']['queues'].Count -ne $queues.Count) { Stop-LaicaiWorkerControlCheck }
    for ($index = 0; $index -lt $queues.Count; $index++) {
        if ($Value['consumer']['queues'][$index] -isnot [string] -or
            $Value['consumer']['queues'][$index] -cne $queues[$index]) { Stop-LaicaiWorkerControlCheck }
    }
}

function Assert-LaicaiWorkerReadyPair($Before, $After) {
    foreach ($key in @('control_directory', 'launch_id', 'launch_sha256')) {
        if ($Before[$key] -cne $After[$key]) { Stop-LaicaiWorkerControlCheck }
    }
    foreach ($family in @('identity', 'worker', 'launcher', 'presence', 'consumer')) {
        foreach ($key in $Before[$family].Keys) {
            if ($key -ceq 'queues') {
                if (($Before[$family][$key] -join ',') -cne ($After[$family][$key] -join ',')) {
                    Stop-LaicaiWorkerControlCheck
                }
            } elseif ($Before[$family][$key] -cne $After[$family][$key]) { Stop-LaicaiWorkerControlCheck }
        }
    }
}

function Assert-LaicaiWorkerStopped($Value, [string]$ControlDirectory) {
    Assert-LaicaiWorkerDirectory $ControlDirectory
    Assert-LaicaiWorkerKeys $Value @(
        'contract', 'control_directory', 'launch_id', 'worker_exit_code', 'launcher_exit_code', 'result_sha256'
    )
    if ($Value['contract'] -cne 'local-worker-control-stopped/v1' -or
        $Value['control_directory'] -isnot [string] -or $Value['control_directory'] -cne $ControlDirectory -or
        $Value['launch_id'] -isnot [string] -or $Value['launch_id'] -cnotmatch '\A[0-9a-f]{32}\z') {
        Stop-LaicaiWorkerControlCheck
    }
    foreach ($key in @('worker_exit_code', 'launcher_exit_code')) {
        Assert-LaicaiWorkerInteger $Value[$key] 0
        if ($Value[$key] -ne 0) { Stop-LaicaiWorkerControlCheck }
    }
    Assert-LaicaiWorkerHash $Value['result_sha256']
}

function Invoke-LaicaiWorkerControlCommand(
    [string]$Python, [string]$Backend, [string[]]$Arguments,
    [ValidateRange(0.001, 30.0)][double]$TimeoutSeconds = 3,
    [switch]$AllowNotReady
) {
    $process = $stdout = $stderr = $bytes = $errorBytes = $null
    try {
        $info = [Diagnostics.ProcessStartInfo]::new()
        $info.FileName = $Python
        $info.WorkingDirectory = $Backend
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.RedirectStandardOutput = $true
        $info.RedirectStandardError = $true
        foreach ($argument in @('-m', 'laicai.worker_control') + $Arguments) { $info.ArgumentList.Add($argument) }
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $process = [Diagnostics.Process]::Start($info)
        $null = $process.SafeHandle
        $stdout = $process.StandardOutput.BaseStream
        $stderr = $process.StandardError.BaseStream
        $bytes = [IO.MemoryStream]::new()
        $errorBytes = [IO.MemoryStream]::new()
        $outBuffer = [byte[]]::new(4096)
        $errBuffer = [byte[]]::new(128)
        $outDone = $errDone = $complete = $false
        $outTask = $stdout.ReadAsync($outBuffer, 0, $outBuffer.Length)
        $errTask = $stderr.ReadAsync($errBuffer, 0, $errBuffer.Length)
        while ($clock.Elapsed.TotalSeconds -lt $TimeoutSeconds) {
            if (-not $outDone -and $outTask.IsCompleted) {
                $count = $outTask.GetAwaiter().GetResult()
                if ($count -eq 0) { $outDone = $true }
                else {
                    if ($bytes.Length + $count -gt 16384) { Stop-LaicaiWorkerControlCheck }
                    $bytes.Write($outBuffer, 0, $count)
                    $outTask = $stdout.ReadAsync($outBuffer, 0, $outBuffer.Length)
                }
            }
            if (-not $errDone -and $errTask.IsCompleted) {
                $count = $errTask.GetAwaiter().GetResult()
                if ($count -eq 0) { $errDone = $true }
                else {
                    if ($errorBytes.Length + $count -gt 128) { Stop-LaicaiWorkerControlCheck }
                    $errorBytes.Write($errBuffer, 0, $count)
                    $errTask = $stderr.ReadAsync($errBuffer, 0, $errBuffer.Length)
                }
            }
            $process.Refresh()
            if ($process.HasExited -and $outDone -and $errDone) { $complete = $true; break }
            [Threading.Thread]::Sleep(5)
        }
        if (-not $complete) { Stop-LaicaiWorkerControlCheck }
        $encoding = [Text.UTF8Encoding]::new($false, $true)
        $errorText = $encoding.GetString($errorBytes.ToArray())
        if ($process.ExitCode -eq 3 -and $AllowNotReady -and $bytes.Length -eq 0 -and
            $errorText -cin @("LOCAL_WORKER_CONTROL_NOT_READY`n", "LOCAL_WORKER_CONTROL_NOT_READY`r`n")) {
            return $null
        }
        if ($process.ExitCode -ne 0 -or $errorBytes.Length -ne 0) { Stop-LaicaiWorkerControlCheck }
        return ,(ConvertFrom-LaicaiWorkerJson ($encoding.GetString($bytes.ToArray())))
    } catch { Stop-LaicaiWorkerControlCheck }
    finally {
        # A deadline is unknown, not authority to terminate the CLI or its Worker.
        foreach ($resource in @($stdout, $stderr, $bytes, $errorBytes, $process)) {
            if ($null -ne $resource) {
                try { $resource.Dispose() } catch { Stop-LaicaiWorkerControlCheck }
            }
        }
    }
}
