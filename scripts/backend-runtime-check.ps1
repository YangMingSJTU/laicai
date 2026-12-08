# Pure wire/ownership validation and a bounded expected-identity CLI.
# Actual startup HTTP probes are owned by the private Python control command.
# PowerShell 7 supplies System.Text.Json; no DateKind-dependent JSON conversion.
if ($PSVersionTable.PSVersion.Major -lt 7) {
    throw 'BACKEND_RUNTIME_POWERSHELL_7_REQUIRED'
}

function Stop-LaicaiRuntimeCheck([string]$Code = 'BACKEND_RUNTIME_INVALID') {
    throw [InvalidOperationException]::new($Code)
}

function ConvertFrom-LaicaiJsonElement($Element) {
    switch ($Element.ValueKind.ToString()) {
        'Object' {
            $value = [Collections.Generic.Dictionary[string, object]]::new([StringComparer]::Ordinal)
            foreach ($property in $Element.EnumerateObject()) {
                if ($value.ContainsKey($property.Name)) { Stop-LaicaiRuntimeCheck }
                $value.Add($property.Name, (ConvertFrom-LaicaiJsonElement $property.Value))
            }
            return ,$value
        }
        'Array' {
            $value = @($Element.EnumerateArray() | ForEach-Object { ConvertFrom-LaicaiJsonElement $_ })
            return ,$value
        }
        'String' { return $Element.GetString() }
        'Number' { return $Element.GetDecimal() }
        'True' { return $true }
        'False' { return $false }
        'Null' { return $null }
        default { Stop-LaicaiRuntimeCheck }
    }
}

function ConvertFrom-LaicaiRuntimeJson([string]$Json) {
    $document = $null
    try {
        if ([string]::IsNullOrEmpty($Json) -or [Text.Encoding]::UTF8.GetByteCount($Json) -gt 16384) {
            Stop-LaicaiRuntimeCheck
        }
        $options = [Text.Json.JsonDocumentOptions]::new()
        $options.MaxDepth = 16
        $document = [Text.Json.JsonDocument]::Parse($Json, $options)
        if ($document.RootElement.ValueKind -ne [Text.Json.JsonValueKind]::Object) {
            Stop-LaicaiRuntimeCheck
        }
        return ,(ConvertFrom-LaicaiJsonElement $document.RootElement)
    } catch {
        Stop-LaicaiRuntimeCheck
    } finally {
        if ($null -ne $document) { $document.Dispose() }
    }
}

function Assert-LaicaiRuntimeKeys($Value, [string[]]$Keys) {
    if ($Value -isnot [Collections.IDictionary] -or $Value.Count -ne $Keys.Count) {
        Stop-LaicaiRuntimeCheck
    }
    foreach ($key in $Value.Keys) {
        if ($key -isnot [string] -or [Array]::IndexOf($Keys, $key) -lt 0) {
            Stop-LaicaiRuntimeCheck
        }
    }
    foreach ($key in $Keys) {
        if ($Value[$key] -isnot [string]) { Stop-LaicaiRuntimeCheck }
    }
}

function Assert-LaicaiExpectedRuntime($Value) {
    Assert-LaicaiRuntimeKeys $Value @(
        'contract', 'schema_revision', 'source_fingerprint', 'database_target_fingerprint',
        'access_policy_fingerprint'
    )
    if ($Value['contract'] -cne 'local-runtime-expected/v2' -or
        $Value['schema_revision'] -cne '0051_intraday_monitor' -or
        $Value['source_fingerprint'] -cnotmatch '^[0-9a-f]{64}$' -or
        $Value['database_target_fingerprint'] -cnotmatch '^[0-9a-f]{64}$' -or
        $Value['access_policy_fingerprint'] -cnotmatch '^[0-9a-f]{64}$') {
        Stop-LaicaiRuntimeCheck
    }
    foreach ($key in @('source_fingerprint', 'database_target_fingerprint', 'access_policy_fingerprint')) {
        if ($Value[$key].Length -ne 64) { Stop-LaicaiRuntimeCheck }
    }
}

function Assert-LaicaiRuntime($Value, $Expected) {
    Assert-LaicaiExpectedRuntime $Expected
    Assert-LaicaiRuntimeKeys $Value @(
        'contract', 'schema_revision', 'source_fingerprint', 'database_target_fingerprint',
        'access_policy_fingerprint', 'api_instance_id', 'started_at', 'scope'
    )
    $identifier = [Guid]::Empty
    $started = [DateTimeOffset]::MinValue
    if ($Value['contract'] -cne 'local-runtime/v2' -or $Value['scope'] -cne 'api_process' -or
        -not [Guid]::TryParse($Value['api_instance_id'], [ref]$identifier) -or
        $identifier.ToString('D') -cne $Value['api_instance_id'] -or
        $Value['started_at'] -cnotmatch '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$' -or
        -not [DateTimeOffset]::TryParse(
            $Value['started_at'], [Globalization.CultureInfo]::InvariantCulture,
            [Globalization.DateTimeStyles]::None, [ref]$started
        ) -or $started.Offset -ne [TimeSpan]::Zero) {
        Stop-LaicaiRuntimeCheck
    }
    foreach ($key in @('schema_revision', 'source_fingerprint', 'database_target_fingerprint', 'access_policy_fingerprint')) {
        if ($Value[$key] -cne $Expected[$key]) { Stop-LaicaiRuntimeCheck }
    }
}

function Assert-LaicaiRuntimePair($Before, $After, $Expected) {
    Assert-LaicaiRuntime $Before $Expected
    Assert-LaicaiRuntime $After $Expected
    if ($Before['api_instance_id'] -cne $After['api_instance_id'] -or
        $Before['started_at'] -cne $After['started_at']) {
        Stop-LaicaiRuntimeCheck 'BACKEND_RUNTIME_CHANGED'
    }
}

function Assert-LaicaiRuntimeHttpResponse(
    [int]$StatusCode, [string]$ResponseUri, [string]$ExpectedUri,
    [string]$CacheControl, [string]$ContentType, [byte[]]$Body, [bool]$RequireNoStore = $true
) {
    try {
        if ($StatusCode -ne 200 -or $ResponseUri -cne $ExpectedUri -or
            $ContentType -cne 'application/json' -or
            ($RequireNoStore -and $CacheControl -cne 'no-store') -or
            $null -eq $Body -or $Body.Length -lt 1 -or $Body.Length -gt 16384) {
            Stop-LaicaiRuntimeCheck
        }
        $encoding = [Text.UTF8Encoding]::new($false, $true)
        return ,(ConvertFrom-LaicaiRuntimeJson ($encoding.GetString($Body)))
    } catch {
        Stop-LaicaiRuntimeCheck
    }
}

function Get-LaicaiExpectedRuntime([string]$Python, [string]$Backend) {
    $process = $null
    try {
        $info = [Diagnostics.ProcessStartInfo]::new()
        $info.FileName = $Python
        $info.WorkingDirectory = $Backend
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.RedirectStandardOutput = $true
        $info.RedirectStandardError = $true
        foreach ($argument in @('-m', 'laicai.platform.runtime_identity', '--expected')) {
            $info.ArgumentList.Add($argument)
        }
        $process = [Diagnostics.Process]::Start($info)
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(15000)) {
            try { $process.Kill() } catch { }
            $null = $process.WaitForExit(2500)
            Stop-LaicaiRuntimeCheck
        }
        if ($process.ExitCode -ne 0) { Stop-LaicaiRuntimeCheck }
        $raw = $stdout.GetAwaiter().GetResult()
        if ($stderr.GetAwaiter().GetResult().Length -ne 0) { Stop-LaicaiRuntimeCheck }
        $value = ConvertFrom-LaicaiRuntimeJson $raw
        Assert-LaicaiExpectedRuntime $value
        return ,$value
    } catch {
        Stop-LaicaiRuntimeCheck 'BACKEND_RUNTIME_EXPECTED_UNAVAILABLE'
    } finally {
        if ($null -ne $process) { $process.Dispose() }
    }
}

function Test-LaicaiServerCommand($Process) {
    # A -c string merely mentioning the server does not establish ownership.
    return $null -ne $Process -and $null -ne $Process.CreationDate -and
        $Process.CommandLine -cmatch '^(?:"[^"]+"|[^\s"]+)\s+-m\s+laicai\.server(?=\s|$)'
}

function Get-LaicaiProcessAnchor($Listener, $Parent, [string]$Python) {
    if (-not (Test-LaicaiServerCommand $Listener)) { Stop-LaicaiRuntimeCheck }
    $root = $Listener
    if ($Listener.ExecutablePath -ine $Python) {
        if (-not (Test-LaicaiServerCommand $Parent) -or $Parent.ExecutablePath -ine $Python -or
            $Listener.ParentProcessId -ne $Parent.ProcessId -or
            $Parent.CreationDate -gt $Listener.CreationDate) { Stop-LaicaiRuntimeCheck }
        $root = $Parent
    }
    return [ordered]@{
        listener_pid = [int]$Listener.ProcessId
        listener_created_at = $Listener.CreationDate.ToUniversalTime().Ticks
        listener_executable = [string]$Listener.ExecutablePath
        listener_command = [string]$Listener.CommandLine
        root_pid = [int]$root.ProcessId
        root_created_at = $root.CreationDate.ToUniversalTime().Ticks
        root_executable = [string]$root.ExecutablePath
        root_command = [string]$root.CommandLine
    }
}

function Assert-LaicaiProcessAnchorPair($Before, $After) {
    $numbers = @('listener_pid', 'listener_created_at', 'root_pid', 'root_created_at')
    $strings = @('listener_executable', 'listener_command', 'root_executable', 'root_command')
    $keys = $numbers + $strings
    foreach ($value in @($Before, $After)) {
        if ($value -isnot [Collections.IDictionary] -or $value.Count -ne $keys.Count) {
            Stop-LaicaiRuntimeCheck
        }
        foreach ($key in $keys) {
            # GenericDictionary exposes IDictionary.Contains only explicitly;
            # parsed JSON also need not preserve the producer's key order.
            if (-not (@($value.Keys) -ccontains $key)) { Stop-LaicaiRuntimeCheck }
        }
        foreach ($key in $numbers) {
            $number = $value[$key]
            if (($number -isnot [int] -and $number -isnot [long] -and $number -isnot [decimal]) -or
                [decimal]$number -le 0 -or [decimal]$number -gt [decimal][long]::MaxValue -or
                [decimal]::Truncate([decimal]$number) -ne [decimal]$number) {
                Stop-LaicaiRuntimeCheck
            }
        }
        foreach ($key in $strings) {
            if ($value[$key] -isnot [string] -or [string]::IsNullOrEmpty($value[$key])) {
                Stop-LaicaiRuntimeCheck
            }
        }
    }
    foreach ($key in $numbers) {
        if ([decimal]$Before[$key] -ne [decimal]$After[$key]) {
            Stop-LaicaiRuntimeCheck 'BACKEND_RUNTIME_PROCESS_CHANGED'
        }
    }
    foreach ($key in $strings) {
        if (-not [string]::Equals($Before[$key], $After[$key], [StringComparison]::Ordinal)) {
            Stop-LaicaiRuntimeCheck 'BACKEND_RUNTIME_PROCESS_CHANGED'
        }
    }
}

function Assert-LaicaiHeldProcessIdentity($Snapshot, $Held) {
    # CIM retains microseconds, while the Windows process handle may retain 100ns.
    if ($null -eq $Snapshot -or $null -eq $Held -or $Held.Id -ne $Snapshot.ProcessId -or
        $Snapshot.CreationDate -isnot [DateTime] -or $Held.StartTime -isnot [DateTime]) {
        Stop-LaicaiRuntimeCheck 'BACKEND_RUNTIME_PROCESS_CHANGED'
    }
    $captured = $Snapshot.CreationDate.ToUniversalTime().Ticks
    $actual = $Held.StartTime.ToUniversalTime().Ticks
    if (($captured - ($captured % 10)) -ne ($actual - ($actual % 10))) {
        Stop-LaicaiRuntimeCheck 'BACKEND_RUNTIME_PROCESS_CHANGED'
    }
}
