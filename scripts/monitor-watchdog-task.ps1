param(
    [Parameter(Mandatory)] [string]$Root,
    [Parameter(Mandatory)] [ValidatePattern('^[0-9a-f]{32}$')] [string]$Deployment,
    [ValidateSet('prepare', 'install', 'status', 'remove')] [string]$Operation = 'status'
)

$ErrorActionPreference = 'Stop'
trap { [Console]::Error.WriteLine('MONITOR_WATCHDOG_TASK_UNCONFIRMED'); exit 3 }
if ($PSVersionTable.PSVersion.Major -lt 7) { throw 'PowerShell 7 is required.' }
$taskRepo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$taskPython = Join-Path $taskRepo 'backend/.venv/Scripts/python.exe'
$taskRoot = (Resolve-Path -LiteralPath $Root).Path
if ((Split-Path -Leaf $taskRoot) -notmatch '^[0-9a-f]{32}$') { throw 'Unknown monitor profile.' }
$taskName = '\LaicaiMonitorWatchdog_' + (Split-Path -Leaf $taskRoot) + '_' + $Deployment
$script:WatchdogTaskRetainedHelpers = [Collections.Generic.List[object]]::new()

function Get-WatchdogTaskHelper {
    # Fixed code, no shell interpolation. No task, SQL, source or process startup
    # occurs at import; lease mode holds only the existing private StoreLease.
    return @'
import hashlib,json,re,subprocess,sys
from datetime import UTC,datetime
from pathlib import Path
from xml.etree import ElementTree as ET
try:
    from laicai.market import monitor_deployment as deployment
    from laicai.market import monitor_runtime as profile
    from laicai.platform import local_control as control
except BaseException:
    print('MONITOR_WATCHDOG_TASK_UNCONFIRMED',file=sys.stderr)
    raise SystemExit(3) from None

PLAN = 'monitor-watchdog-task-plan/v1'
FIELDS = {'contract','root','deployment_id','deployment_sha256','base_profile_sha256',
          'owner_sid','task_name','python','working_directory','receipt_dir','expected_xml_sha256','start_boundary'}
MARKERS = ('active.json','running.lock','supervisor-active.json')

def require(value):
    profile.require(value)

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def receipt_clock(value):
    # The original PowerShell install receipt used .NET's seven-digit UTC
    # timestamp. Admit its calendar shape locally without rewriting any bytes
    # or making it a source/control clock. No ordering uses this parsed copy.
    match=re.fullmatch(r'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6})\d(Z|\+00:00)',value) if type(value) is str else None
    control.clock(match[1]+match[2] if match else value)

def matching_watchdog_task(actual,expected):
    """Whole-task equality; normalize only this new TimeTrigger's UTC instant.

    Scheduler may serialize the same StartBoundary as Z, an explicit offset or
    a system-local timestamp. The immutable boundary has second precision. No
    interval, repetition end, user, path, action or other XML member is relaxed.
    """
    def normalized(text):
        require(type(text) is str and 0<len(text.encode('utf8'))<=profile.windows.MAX_XML and '<!' not in text)
        tree=ET.fromstring(text)
        ns='{'+profile.windows.NS+'}'
        triggers=tree.findall(ns+'Triggers/'+ns+'TimeTrigger')
        require(len(triggers)==1)
        # Scheduler omits these two schema-default leaves. Normalize only
        # their documented values; explicit false/true inversions still fail.
        # https://learn.microsoft.com/en-us/windows/win32/taskschd/taskschedulerschema-triggerbasetype-complextype
        # https://learn.microsoft.com/en-us/windows/win32/taskschd/taskschedulerschema-repetitiontype-complextype
        if triggers[0].find(ns+'Enabled') is None:
            ET.SubElement(triggers[0],ns+'Enabled').text='true'
        repetitions=triggers[0].findall(ns+'Repetition')
        require(len(repetitions)==1)
        if repetitions[0].find(ns+'StopAtDurationEnd') is None:
            ET.SubElement(repetitions[0],ns+'StopAtDurationEnd').text='false'
        boundary=triggers[0].findall(ns+'StartBoundary')
        require(len(boundary)==1 and not boundary[0].attrib and not list(boundary[0]))
        value=boundary[0].text
        require(type(value) is str and re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.0{1,7})?(?:Z|[+-]\d{2}:\d{2})?',value))
        instant=datetime.fromisoformat(value.replace('Z','+00:00'))
        # A naive Scheduler boundary is system-local by the Windows contract.
        instant=instant.astimezone(UTC)
        boundary[0].text=instant.strftime('%Y-%m-%dT%H:%M:%SZ')
        return ET.tostring(tree,encoding='unicode')
    try:
        return profile.matching_task(normalized(actual),normalized(expected))
    except Exception:
        return False

def xml_document(root,dep,seal,sid,python,working,start_boundary):
    name = '\\LaicaiMonitorWatchdog_' + root.name + '_' + dep
    task = ET.Element('Task',{'xmlns':profile.windows.NS,'version':'1.2'})
    registration = ET.SubElement(task,'RegistrationInfo')
    for key,value in (('Author',sid),('URI',name),('Description',
        'Laicai monitor watchdog '+root.name+'; deployment '+dep+'; seal '+seal)):
        ET.SubElement(registration,key).text=value
    trigger=ET.SubElement(ET.SubElement(task,'Triggers'),'LogonTrigger')
    ET.SubElement(trigger,'Enabled').text='true'
    ET.SubElement(trigger,'UserId').text=sid
    principal=ET.SubElement(ET.SubElement(task,'Principals'),'Principal',{'id':'Monitor'})
    for key,value in (('UserId',sid),('LogonType','InteractiveToken'),('RunLevel','LeastPrivilege')):
        ET.SubElement(principal,key).text=value
    settings=ET.SubElement(task,'Settings')
    for key,value in (profile.windows._SETTINGS | {'Hidden':'true','StartWhenAvailable':'true'}).items():
        ET.SubElement(settings,key).text=value
    idle=ET.SubElement(settings,'IdleSettings')
    ET.SubElement(idle,'StopOnIdleEnd').text='false'
    ET.SubElement(idle,'RestartOnIdle').text='false'
    timed=ET.SubElement(task.find('Triggers'),'TimeTrigger')
    repeat=ET.SubElement(timed,'Repetition')
    ET.SubElement(repeat,'Interval').text='PT1M'
    ET.SubElement(repeat,'StopAtDurationEnd').text='false'
    ET.SubElement(timed,'StartBoundary').text=start_boundary
    ET.SubElement(timed,'Enabled').text='true'
    action=ET.SubElement(ET.SubElement(task,'Actions',{'Context':'Monitor'}),'Exec')
    ET.SubElement(action,'Command').text=profile.windows._path(python)
    ET.SubElement(action,'Arguments').text=subprocess.list2cmdline([
        '-I','-B','-m','laicai.market.monitor_supervisor','run','--root',
        profile.windows._path(root),'--deployment',dep])
    ET.SubElement(action,'WorkingDirectory').text=profile.windows._path(working)
    return ET.tostring(task,encoding='unicode')

def locations(root,dep):
    root=profile.private_root(root)
    require(type(dep) is str and control.ID.fullmatch(dep))
    return root,root/'watchdog-tasks'/dep

def plan(root,dep):
    binding=deployment.load(root,dep,current=True)
    root,directory=locations(binding.root,dep)
    sid=binding.base_document['owner_sid']
    python=binding.effective_document['python']
    working=str(control.REPO)
    start=control.clock(binding.deployment_document['created_at']).replace(microsecond=0).strftime('%Y-%m-%dT%H:%M:%SZ')
    xml=xml_document(root,dep,binding.deployment_seal,sid,python,working,start)
    require(deployment.load(root,dep,current=True,expected_seal=binding.deployment_seal).base_seal
            == binding.base_seal)
    value={'contract':PLAN,'root':str(root),'deployment_id':dep,
           'deployment_sha256':binding.deployment_seal,'base_profile_sha256':binding.base_seal,
           'owner_sid':sid,'task_name':'\\LaicaiMonitorWatchdog_'+root.name+'_'+dep,
           'python':python,'working_directory':working,'receipt_dir':str(directory),
           'expected_xml_sha256':sha(xml.encode('utf8')),'expected_xml':xml,'start_boundary':start}
    return value

def write_bytes(path,raw):
    control._unlinked(path)
    with path.open('xb') as stream:
        require(stream.write(raw)==len(raw))
        stream.flush()
        import os
        os.fsync(stream.fileno())

def create(root,dep):
    value=plan(root,dep)
    root,directory=locations(root,dep)
    parent=control._private(directory.parent,create=not directory.parent.exists())
    require(parent==directory.parent)
    control._private(directory,create=True)
    xml=value.pop('expected_xml')
    write_bytes(directory/'expected.xml',xml.encode('utf8'))
    seal=control._write(directory/'binding.json',value)
    control._write(directory/'install-intent.json',{
        'contract':'monitor-watchdog-task-install/v1','task':value['task_name'],
        'binding_sha256':seal,'expected_xml_sha256':value['expected_xml_sha256'],
        'status':'outcome_unconfirmed','recorded_at':control.now()})
    return original(root,dep)

def original(root,dep):
    root,directory=locations(root,dep)
    control._private(directory.parent)
    control._private(directory)
    value,seal=control._read(directory/'binding.json')
    control.closed(value,FIELDS)
    require(value['contract']==PLAN and value['root']==str(root) and value['deployment_id']==dep)
    require(value['owner_sid']==profile.windows.current_sid())
    require(value['task_name']=='\\LaicaiMonitorWatchdog_'+root.name+'_'+dep)
    require(value['receipt_dir']==str(directory))
    for key in ('deployment_sha256','base_profile_sha256','expected_xml_sha256'):
        require(type(value[key]) is str and control.HASH.fullmatch(value[key]))
    for key in ('python','working_directory'):
        require(type(value[key]) is str and Path(value[key]).is_absolute())
    raw=profile.regular_bytes(directory/'expected.xml',profile.windows.MAX_XML)
    require(sha(raw)==value['expected_xml_sha256'])
    xml=raw.decode('utf8',errors='strict')
    control.clock(value['start_boundary'])
    expected=xml_document(root,dep,value['deployment_sha256'],value['owner_sid'],
                          value['python'],value['working_directory'],value['start_boundary'])
    require(matching_watchdog_task(xml,expected))
    intent,_=control._read(directory/'install-intent.json')
    control.closed(intent,{'contract','task','binding_sha256','expected_xml_sha256','status','recorded_at'})
    require(intent['contract']=='monitor-watchdog-task-install/v1'
            and intent['task']==value['task_name'] and intent['binding_sha256']==seal
            and intent['expected_xml_sha256']==value['expected_xml_sha256']
            and intent['status']=='outcome_unconfirmed')
    control.clock(intent['recorded_at'])
    confirmed=False
    if (directory/'registered.xml').exists():
        registered=profile.regular_bytes(directory/'registered.xml',profile.windows.MAX_XML)
        require(matching_watchdog_task(registered.decode('utf8',errors='strict'),xml))
        if (directory/'install-confirmed.json').exists():
            receipt,_=control._read(directory/'install-confirmed.json')
            require(receipt=={'contract':'monitor-watchdog-task-installed/v1',
                'task':value['task_name'],'status':'registered','binding_sha256':seal,
                'expected_xml_sha256':value['expected_xml_sha256'],
                'registered_xml_sha256':sha(registered),'recorded_at':receipt.get('recorded_at')})
            receipt_clock(receipt['recorded_at'])
            confirmed=True
    else:
        require(not (directory/'install-confirmed.json').exists())
    return value | {'expected_xml':xml,'binding_sha256':seal,'install_confirmed':confirmed}

def lease(root,dep,nonce):
    from laicai.market.monitor_windows import StoreLease
    require(type(nonce) is str and control.ID.fullmatch(nonce))
    value=original(root,dep)
    require(value['install_confirmed'] is True)
    held={'contract':'monitor-watchdog-task-remove-lease/v1','root':value['root'],
          'deployment_id':dep,'deployment_sha256':value['deployment_sha256'],
          'binding_sha256':value['binding_sha256'],'task':value['task_name'],'nonce':nonce}
    with StoreLease(Path(value['root'])) as handle:
        require(not any((Path(value['root'])/name).exists() for name in MARKERS))
        print(json.dumps(held | {'held':True}),flush=True)
        require(sys.stdin.readline(128).rstrip('\r\n')=='release:'+nonce)
    require(handle.cleanup_confirmed is True)
    print(json.dumps(held | {'released':True}),flush=True)

def main():
    mode,root,dep=sys.argv[1:4]
    if mode=='lease':
        lease(root,dep,sys.argv[4]);return
    if mode=='match':
        raw=sys.stdin.buffer.read(control.CAP+1)
        value=control.decode(raw)
        control.closed(value,{'actual','expected'})
        require(matching_watchdog_task(value['actual'],value['expected']))
        return
    require(mode in {'prepare','create','original'})
    result={'prepare':plan,'create':create,'original':original}[mode](root,dep)
    print(json.dumps(result,ensure_ascii=True,sort_keys=True),flush=True)

if __name__=='__main__':
    try:
        main()
    except BaseException:
        print('MONITOR_WATCHDOG_TASK_UNCONFIRMED',file=sys.stderr)
        raise SystemExit(3) from None
'@
}

function Write-WatchdogTaskOnce([string]$Path, [string]$Content) {
    $stream = [IO.FileStream]::new($Path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        $bytes = [Text.UTF8Encoding]::new($false).GetBytes($Content)
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush($true)
    }
    finally { $stream.Dispose() }
}

function Get-WatchdogTaskUtcNow {
    return [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss.ffffffZ', [Globalization.CultureInfo]::InvariantCulture)
}

function Invoke-WatchdogTaskHelper([string]$Action, [string]$InputText = '') {
    $helperCode = Get-WatchdogTaskHelper
    if ($InputText) { $lines = $InputText | & $taskPython -I -B -c $helperCode $Action $taskRoot $Deployment }
    else { $lines = & $taskPython -I -B -c $helperCode $Action $taskRoot $Deployment }
    if ($LASTEXITCODE -ne 0) { throw 'Watchdog task binding is not confirmed.' }
    return ($lines -join "`n")
}

function Get-WatchdogTask([object]$Folder, [string]$Name) {
    try { return $Folder.GetTask($Name) }
    catch {
        $problem = $_.Exception
        while ($null -ne $problem) {
            if ($problem.HResult -eq -2147024894) { return $null }
            $problem = $problem.InnerException
        }
        throw 'Task lookup was not confirmed.'
    }
}

function Assert-WatchdogTaskXml([string]$Actual, [string]$Expected) {
    $comparison = @{actual=$Actual; expected=$Expected} | ConvertTo-Json -Compress
    $null = Invoke-WatchdogTaskHelper 'match' $comparison
}

function Assert-WatchdogTaskIdle([object]$Task, [object]$Service, [string]$Name) {
    if ([int]$Task.State -ne 3 -or [int]($Task.GetInstances(0).Count) -ne 0) {
        throw 'Task is not confirmed idle.'
    }
    if (@($Service.GetRunningTasks(1) | Where-Object { $_.Path -ceq $Name }).Count -ne 0) {
        throw 'Task has a queued or hidden running instance.'
    }
    foreach ($marker in @('active.json','running.lock','supervisor-active.json')) {
        if (Test-Path -LiteralPath (Join-Path $taskRoot $marker)) {
            throw 'Confirm the original supervisor stop before removing its task.'
        }
    }
}

function Read-WatchdogLeaseLine([object]$Process) {
    $read = $Process.StandardOutput.ReadLineAsync()
    if (-not $read.Wait(10000)) { throw 'Watchdog task lease response was not confirmed.' }
    $line = $read.GetAwaiter().GetResult()
    if ($null -eq $line -or $line.Length -gt 8192) { throw 'Watchdog task lease response was not closed.' }
    return ($line | ConvertFrom-Json)
}

function Assert-WatchdogLeaseReceipt([object]$Receipt, [object]$Plan, [string]$Nonce, [string]$Flag) {
    $keys = @($Receipt.PSObject.Properties.Name | Sort-Object)
    $expected = @('contract','root','deployment_id','deployment_sha256','binding_sha256','task','nonce',$Flag) | Sort-Object
    if (($keys -join ',') -cne ($expected -join ',') -or
        $Receipt.contract -cne 'monitor-watchdog-task-remove-lease/v1' -or
        $Receipt.root -cne $taskRoot -or $Receipt.deployment_id -cne $Deployment -or
        $Receipt.deployment_sha256 -cne $Plan.deployment_sha256 -or
        $Receipt.binding_sha256 -cne $Plan.binding_sha256 -or $Receipt.task -cne $taskName -or
        $Receipt.nonce -cne $Nonce -or $Receipt.$Flag -isnot [bool] -or -not $Receipt.$Flag) {
        throw 'Watchdog task lease identity was not confirmed.'
    }
}

function Start-WatchdogTaskLease([object]$Plan, [string]$Nonce) {
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $taskPython
    $info.WorkingDirectory = $taskRepo
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardInput = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    foreach ($item in @('-I','-B','-c',(Get-WatchdogTaskHelper),'lease',$taskRoot,$Deployment,$Nonce)) {
        $info.ArgumentList.Add($item)
    }
    $process = [Diagnostics.Process]::new()
    $process.StartInfo = $info
    $started = $false
    try {
        if (-not $process.Start()) { throw 'Watchdog task lease launch was not confirmed.' }
        $started = $true
        $receipt = Read-WatchdogLeaseLine $process
        Assert-WatchdogLeaseReceipt $receipt $Plan $Nonce 'held'
        if ($process.HasExited) { throw 'Watchdog task lease is no longer held.' }
        return $process
    }
    catch {
        if ($started) {
            try {
                $process.StandardInput.Close()
                if (-not $process.WaitForExit(10000)) { $script:WatchdogTaskRetainedHelpers.Add($process) }
                else { $process.Dispose() }
            }
            catch { $script:WatchdogTaskRetainedHelpers.Add($process) }
        }
        else { $process.Dispose() }
        throw 'Watchdog task lease acquisition was not confirmed.'
    }
}

function Close-WatchdogTaskLease([object]$Process, [object]$Plan, [string]$Nonce) {
    try {
        $Process.StandardInput.WriteLine('release:' + $Nonce)
        $Process.StandardInput.Flush()
        $Process.StandardInput.Close()
        $receipt = Read-WatchdogLeaseLine $Process
        Assert-WatchdogLeaseReceipt $receipt $Plan $Nonce 'released'
        if (-not $Process.WaitForExit(10000) -or $Process.ExitCode -ne 0) {
            throw 'Watchdog task lease exit was not confirmed.'
        }
        $Process.Dispose()
    }
    catch {
        try { $Process.StandardInput.Close() } catch {}
        $script:WatchdogTaskRetainedHelpers.Add($Process)
        throw 'Watchdog task lease release was not confirmed.'
    }
}

function Invoke-WatchdogTaskRemoval([object]$Folder, [object]$Service, [object]$Plan) {
    if ($Plan.install_confirmed -isnot [bool] -or -not $Plan.install_confirmed) {
        throw 'Original task installation is not confirmed.'
    }
    $task = Get-WatchdogTask $Folder $taskName
    if ($null -eq $task) { throw 'Original supervisor task is absent.' }
    Assert-WatchdogTaskXml $task.Xml $Plan.expected_xml
    Assert-WatchdogTaskIdle $task $Service $taskName
    $nonce = [guid]::NewGuid().ToString('N')
    $stem = Join-Path $Plan.receipt_dir ('remove-' + $nonce)
    Write-WatchdogTaskOnce ($stem + '.intent.json') (@{
        contract='monitor-watchdog-task-remove/v1'; task=$taskName; root=$taskRoot;
        deployment_id=$Deployment; deployment_sha256=$Plan.deployment_sha256;
        binding_sha256=$Plan.binding_sha256; status='outcome_unconfirmed';
        recorded_at=(Get-WatchdogTaskUtcNow) } | ConvertTo-Json -Compress)
    $lease = Start-WatchdogTaskLease $Plan $nonce
    $removed = $false
    try {
        $fresh = Get-WatchdogTask $Folder $taskName
        if ($null -eq $fresh) { throw 'Original task disappeared before removal.' }
        Assert-WatchdogTaskXml $fresh.Xml $Plan.expected_xml
        Assert-WatchdogTaskIdle $fresh $Service $taskName
        if ($lease.HasExited) { throw 'Original supervisor task lease exited early.' }
        Write-WatchdogTaskOnce ($stem + '.before.xml') ([string]$fresh.Xml)
        $Folder.DeleteTask($taskName, 0)
        if ($null -ne (Get-WatchdogTask $Folder $taskName)) { throw 'Task removal was not observed.' }
        if (@($Service.GetRunningTasks(1) | Where-Object { $_.Path -ceq $taskName }).Count -ne 0) {
            throw 'Deleted task still has a hidden running instance.'
        }
        Write-WatchdogTaskOnce ($stem + '.observed.json') (@{
            contract='monitor-watchdog-task-remove-observation/v1'; task=$taskName;
            status='task_absent'; recorded_at=(Get-WatchdogTaskUtcNow) } | ConvertTo-Json -Compress)
        $removed = $true
    }
    finally { Close-WatchdogTaskLease $lease $Plan $nonce }
    if (-not $removed) { throw 'Watchdog task removal was not confirmed.' }
    $result = @{contract='monitor-watchdog-task-removed/v1'; task=$taskName; status='removed';
        deployment_id=$Deployment; deployment_sha256=$Plan.deployment_sha256;
        binding_sha256=$Plan.binding_sha256; lease_released=$true;
        desired_state_changed=$false; recorded_at=(Get-WatchdogTaskUtcNow)}
    Write-WatchdogTaskOnce ($stem + '.confirmed.json') ($result | ConvertTo-Json -Compress)
    return [pscustomobject]$result
}

$taskMode = if ($Operation -in @('prepare','install')) { 'prepare' } else { 'original' }
$taskPlanText = Invoke-WatchdogTaskHelper $taskMode
$taskPlan = $taskPlanText | ConvertFrom-Json
if ($taskPlan.task_name -cne $taskName -or $taskPlan.root -cne $taskRoot -or
    $taskPlan.deployment_id -cne $Deployment) { throw 'Task plan identity is not confirmed.' }
if ($Operation -eq 'prepare') { $taskPlanText; exit 0 }

$taskService = New-Object -ComObject 'Schedule.Service'
$taskService.Connect()
$taskFolder = $taskService.GetFolder('\')
$taskExisting = Get-WatchdogTask $taskFolder $taskName
if ($Operation -eq 'install') {
    if ($null -ne $taskExisting) { throw 'Task already exists; it was not replaced.' }
    $created = (Invoke-WatchdogTaskHelper 'create') | ConvertFrom-Json
    if ($created.deployment_sha256 -cne $taskPlan.deployment_sha256 -or
        $created.expected_xml -cne $taskPlan.expected_xml -or
        $created.expected_xml_sha256 -cne $taskPlan.expected_xml_sha256) {
        throw 'Approved task plan changed before registration.'
    }
    $taskPlan = $created
    # TASK_CREATE only, InteractiveToken, current SID, no password or update.
    $registered = $taskFolder.RegisterTask($taskName, $taskPlan.expected_xml, 2, $taskPlan.owner_sid, $null, 3, $null)
    Write-WatchdogTaskOnce (Join-Path $taskPlan.receipt_dir 'registration-returned.xml') ([string]$registered.Xml)
    Assert-WatchdogTaskXml $registered.Xml $taskPlan.expected_xml
    $taskExisting = Get-WatchdogTask $taskFolder $taskName
    if ($null -eq $taskExisting) { throw 'New task was not independently observed.' }
    Write-WatchdogTaskOnce (Join-Path $taskPlan.receipt_dir 'registration-observed.xml') ([string]$taskExisting.Xml)
    Assert-WatchdogTaskXml $taskExisting.Xml $taskPlan.expected_xml
    $registeredPath = Join-Path $taskPlan.receipt_dir 'registered.xml'
    Write-WatchdogTaskOnce $registeredPath ([string]$taskExisting.Xml)
    $confirmation = @{contract='monitor-watchdog-task-installed/v1'; task=$taskName; status='registered';
        binding_sha256=$taskPlan.binding_sha256; expected_xml_sha256=$taskPlan.expected_xml_sha256;
        registered_xml_sha256=(Get-FileHash -LiteralPath $registeredPath -Algorithm SHA256).Hash.ToLowerInvariant();
        recorded_at=(Get-WatchdogTaskUtcNow)}
    Write-WatchdogTaskOnce (Join-Path $taskPlan.receipt_dir 'install-confirmed.json') ($confirmation | ConvertTo-Json -Compress)
    [pscustomobject]@{status='registered'; task=$taskName; deployment_id=$Deployment;
        desired_state_changed=$false; task_run_invoked=$false; actual_instance_start='not_observed_by_install';
        resume_command=@($taskPython,'-I','-B','-m','laicai.market.monitor_supervisor','resume','--root',$taskRoot,'--deployment',$Deployment)} | ConvertTo-Json -Compress
    exit 0
}

if ($null -eq $taskExisting) { throw 'Owned supervisor task does not exist.' }
Assert-WatchdogTaskXml $taskExisting.Xml $taskPlan.expected_xml
if ($Operation -eq 'remove') {
    Invoke-WatchdogTaskRemoval $taskFolder $taskService $taskPlan | ConvertTo-Json -Compress
    exit 0
}
$hiddenInstances = @($taskService.GetRunningTasks(1) | Where-Object { $_.Path -ceq $taskName }).Count
[pscustomobject]@{status='task_observed'; task=$taskName; deployment_id=$Deployment;
    deployment_sha256=$taskPlan.deployment_sha256; install_confirmed=$taskPlan.install_confirmed;
    state=[int]$taskExisting.State; hidden_running_instances=$hiddenInstances;
    last_task_result=[long]$taskExisting.LastTaskResult; enabled=[bool]$taskExisting.Enabled;
    desired_state_changed=$false} | ConvertTo-Json -Compress
