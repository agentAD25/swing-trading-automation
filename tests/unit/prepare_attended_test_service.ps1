# One-time Operator setup for dedicated-service start/stop during the test campaign.
# This script does not start PostgreSQL, connect, migrate, grant, or revoke.
# Protected service postgresql-x64-16 is never modified.
# The ACL grant targets the verified AlphaDrip Operator SID, not the elevated caller.
param(
    [switch]$Apply,
    [switch]$Validate
)

$ErrorActionPreference = "Stop"
$DedicatedName = "postgresql-swingtrade-16"
$ProtectedName = "postgresql-x64-16"
$OperatorAccountName = "AlphaDrip"
$ExpectedOperatorSid = "S-1-5-21-3743536133-2908991368-2530198406-1001"
$RequiredRights = "RPWPLC"

function Fail([string]$Code) {
    Write-Host $Code
    exit 2
}

function Get-ServiceDescriptor([string]$Name) {
    $sd = & sc.exe sdshow $Name
    if ($LASTEXITCODE -ne 0) {
        Fail "SERVICE_QUERY_FAILED"
    }
    $parts = @()
    foreach ($line in @($sd)) {
        if ($null -eq $line) {
            continue
        }
        $trimmed = ([string]$line).Trim()
        if ($trimmed -ne "") {
            $parts += $trimmed
        }
    }
    if ($parts.Count -lt 1) {
        Fail "SERVICE_QUERY_FAILED"
    }
    return ($parts -join "")
}

function Get-DescriptorPrefix([string]$Descriptor) {
    $dIndex = $Descriptor.IndexOf("D:")
    if ($dIndex -lt 0) {
        Fail "SERVICE_DESCRIPTOR_REJECTED"
    }
    if ($dIndex -eq 0) {
        return ""
    }
    return $Descriptor.Substring(0, $dIndex)
}

function Get-Dacl([string]$Descriptor) {
    $dIndex = $Descriptor.IndexOf("D:")
    if ($dIndex -lt 0) {
        Fail "SERVICE_DESCRIPTOR_REJECTED"
    }
    $sIndex = $Descriptor.IndexOf("S:")
    if ($sIndex -gt $dIndex) {
        return $Descriptor.Substring($dIndex, $sIndex - $dIndex)
    }
    return $Descriptor.Substring($dIndex)
}

function Get-Sacl([string]$Descriptor) {
    $sIndex = $Descriptor.IndexOf("S:")
    if ($sIndex -lt 0) {
        return ""
    }
    return $Descriptor.Substring($sIndex)
}

function Resolve-OperatorSid {
    $machine = $env:COMPUTERNAME
    if ([string]::IsNullOrWhiteSpace($machine)) {
        Fail "OPERATOR_IDENTITY_ABSENT"
    }
    $names = @(
        ($machine + "\" + $OperatorAccountName),
        $OperatorAccountName
    )
    $sids = New-Object System.Collections.Generic.List[string]
    foreach ($name in $names) {
        try {
            $translated = (
                New-Object System.Security.Principal.NTAccount($name)
            ).Translate([System.Security.Principal.SecurityIdentifier]).Value
            if (-not $sids.Contains($translated)) {
                $sids.Add($translated)
            }
        }
        catch {
            continue
        }
    }
    if ($sids.Count -eq 0) {
        Fail "OPERATOR_IDENTITY_ABSENT"
    }
    if ($sids.Count -gt 1) {
        Fail "OPERATOR_IDENTITY_AMBIGUOUS"
    }
    $sid = $sids[0]
    if ($sid -ne $ExpectedOperatorSid) {
        Fail "OPERATOR_IDENTITY_CHANGED"
    }
    if ($sid.StartsWith("S-1-5-32-")) {
        Fail "OPERATOR_IDENTITY_UNEXPECTED"
    }
    try {
        $back = (
            New-Object System.Security.Principal.SecurityIdentifier($sid)
        ).Translate([System.Security.Principal.NTAccount]).Value
    }
    catch {
        Fail "OPERATOR_IDENTITY_ABSENT"
    }
    $expectedBack = $machine + "\" + $OperatorAccountName
    if ($back -ne $expectedBack) {
        Fail "OPERATOR_IDENTITY_UNEXPECTED"
    }
    return $sid
}

function Get-OperatorAce([string]$Sid) {
    return "(A;;" + $RequiredRights + ";;;" + $Sid + ")"
}

function Get-RightTokens([string]$Rights) {
    if ([string]::IsNullOrWhiteSpace($Rights)) {
        Fail "SERVICE_DESCRIPTOR_REJECTED"
    }
    if ($Rights.StartsWith("0x") -or $Rights.StartsWith("0X")) {
        Fail "SERVICE_DESCRIPTOR_REJECTED"
    }
    if (($Rights.Length % 2) -ne 0) {
        Fail "SERVICE_DESCRIPTOR_REJECTED"
    }
    $tokens = New-Object System.Collections.Generic.List[string]
    for ($i = 0; $i -lt $Rights.Length; $i += 2) {
        $token = $Rights.Substring($i, 2)
        if ($tokens.Contains($token)) {
            Fail "SERVICE_DESCRIPTOR_REJECTED"
        }
        $tokens.Add($token)
    }
    return $tokens
}

function Get-SortedRights([string]$Rights) {
    $tokens = @(Get-RightTokens $Rights)
    return (($tokens | Sort-Object) -join "")
}

function Test-SameRights([string]$Left, [string]$Right) {
    return (Get-SortedRights $Left) -eq (Get-SortedRights $Right)
}

function Get-DaclAces([string]$Descriptor) {
    $dacl = Get-Dacl $Descriptor
    $aces = New-Object System.Collections.Generic.List[object]
    $matches = [regex]::Matches($dacl, "\(([^;]*);([^;]*);([^;]*);([^;]*);([^;]*);([^)]*)\)")
    foreach ($match in $matches) {
        $ace = New-Object PSObject -Property @{
            Type = $match.Groups[1].Value
            Flags = $match.Groups[2].Value
            Rights = $match.Groups[3].Value
            ObjectGuid = $match.Groups[4].Value
            InheritGuid = $match.Groups[5].Value
            Sid = $match.Groups[6].Value
            Text = $match.Value
        }
        $aces.Add($ace)
    }
    if ($aces.Count -lt 1) {
        Fail "SERVICE_DESCRIPTOR_REJECTED"
    }
    return $aces
}

function Test-SameAce($Left, $Right) {
    if ($Left.Type -ne $Right.Type) {
        return $false
    }
    if ($Left.Flags -ne $Right.Flags) {
        return $false
    }
    if ($Left.ObjectGuid -ne $Right.ObjectGuid) {
        return $false
    }
    if ($Left.InheritGuid -ne $Right.InheritGuid) {
        return $false
    }
    if ($Left.Sid -ne $Right.Sid) {
        return $false
    }
    return Test-SameRights $Left.Rights $Right.Rights
}

function Test-OperatorAce([string]$Descriptor, [string]$Sid) {
    $aces = @(Get-DaclAces $Descriptor)
    $matched = 0
    foreach ($ace in $aces) {
        if ($ace.Sid -ne $Sid) {
            continue
        }
        if ($ace.Type -ne "A") {
            return $false
        }
        if ($ace.Flags -ne "" -or $ace.ObjectGuid -ne "" -or $ace.InheritGuid -ne "") {
            return $false
        }
        if (-not (Test-SameRights $ace.Rights $RequiredRights)) {
            return $false
        }
        $matched += 1
    }
    return $matched -eq 1
}

function Test-SidPresent([string]$Descriptor, [string]$Sid) {
    $aces = @(Get-DaclAces $Descriptor)
    foreach ($ace in $aces) {
        if ($ace.Sid -eq $Sid) {
            return $true
        }
    }
    return $false
}

function Add-OperatorAce([string]$Descriptor, [string]$Sid) {
    if ($Sid -ne $ExpectedOperatorSid) {
        Fail "OPERATOR_IDENTITY_UNEXPECTED"
    }
    if (Test-OperatorAce $Descriptor $Sid) {
        return $Descriptor
    }
    if (Test-SidPresent $Descriptor $Sid) {
        Fail "OPERATOR_ACE_UNEXPECTED"
    }
    $prefix = Get-DescriptorPrefix $Descriptor
    $dacl = Get-Dacl $Descriptor
    $sacl = Get-Sacl $Descriptor
    return ($prefix + $dacl + (Get-OperatorAce $Sid) + $sacl)
}

function Test-PreservedAces([string]$Before, [string]$After) {
    $beforeAces = @(Get-DaclAces $Before)
    $afterAces = @(Get-DaclAces $After)
    foreach ($beforeAce in $beforeAces) {
        $found = $false
        foreach ($afterAce in $afterAces) {
            if (Test-SameAce $beforeAce $afterAce) {
                $found = $true
                break
            }
        }
        if (-not $found) {
            return $false
        }
    }
    $beforeSacl = Get-Sacl $Before
    $afterSacl = Get-Sacl $After
    if ($beforeSacl -ne "" -and $beforeSacl -ne $afterSacl) {
        return $false
    }
    $beforePrefix = Get-DescriptorPrefix $Before
    $afterPrefix = Get-DescriptorPrefix $After
    if ($beforePrefix -ne "" -and $beforePrefix -ne $afterPrefix) {
        return $false
    }
    return $true
}

function Test-SameDacl([string]$Left, [string]$Right) {
    if (-not (Test-PreservedAces $Left $Right)) {
        return $false
    }
    if (-not (Test-PreservedAces $Right $Left)) {
        return $false
    }
    return $true
}

function Show-Service([string]$Name) {
    $svc = Get-Service -Name $Name
    $cim = Get-CimInstance Win32_Service -Filter "Name='$Name'"
    if ($null -eq $cim) {
        Fail "SERVICE_QUERY_FAILED"
    }
    Write-Host ("{0} status={1} start={2}" -f $Name, $svc.Status, $cim.StartMode)
}

function Assert-ProtectedService {
    $protectedService = Get-Service -Name $ProtectedName
    $protectedCim = Get-CimInstance Win32_Service -Filter "Name='$ProtectedName'"
    if ($null -eq $protectedCim) {
        Fail "SERVICE_QUERY_FAILED"
    }
    $protectedStatus = [string]$protectedService.Status
    $protectedStart = [string]$protectedCim.StartMode
    $running = $protectedStatus -eq "Running"
    $automatic = ($protectedStart -eq "Auto") -or ($protectedStart -eq "Automatic")
    if (-not $running -or -not $automatic) {
        Fail "PROTECTED_SERVICE_MODIFIED"
    }
}

if ($MyInvocation.InvocationName -eq ".") {
    return
}

if ($Apply -and $Validate) {
    Fail "SERVICE_SETUP_MODE_REJECTED"
}

Write-Host "READ_ONLY dedicated and protected service observation"
Show-Service $DedicatedName
Show-Service $ProtectedName
Assert-ProtectedService

$operatorSid = Resolve-OperatorSid
$caller = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$callerSid = $caller.User.Value
$dedicatedDescriptor = Get-ServiceDescriptor $DedicatedName
$protectedDescriptor = Get-ServiceDescriptor $ProtectedName
$operatorAcePresent = Test-OperatorAce $dedicatedDescriptor $operatorSid

Write-Host ("operator_account={0}\{1}" -f $env:COMPUTERNAME, $OperatorAccountName)
Write-Host ("operator_sid={0}" -f $operatorSid)
Write-Host ("expected_operator_sid={0}" -f $ExpectedOperatorSid)
Write-Host ("caller_identity={0}" -f $caller.Name)
Write-Host ("caller_sid={0}" -f $callerSid)
Write-Host ("caller_is_operator={0}" -f ($callerSid -eq $operatorSid))
Write-Host ("operator_ace_present={0}" -f $operatorAcePresent)
Write-Host "This setup grants start/stop/query on postgresql-swingtrade-16 only."
Write-Host "The grant target is the verified AlphaDrip Operator SID."
Write-Host "It does not grant service-configuration authority to pytest."
Write-Host "It does not modify postgresql-x64-16."

if ($Validate) {
    if (-not $operatorAcePresent) {
        Fail "OPERATOR_SERVICE_RIGHTS_ABSENT"
    }
    Write-Host "OPERATOR_SERVICE_RIGHTS_PRESENT"
    exit 0
}

if (-not $Apply) {
    Write-Host "READ_ONLY complete. Re-run elevated with -Apply to grant dedicated start/stop."
    exit 0
}

$principal = New-Object System.Security.Principal.WindowsPrincipal($caller)
$elevated = $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $elevated) {
    Fail "ELEVATION_REQUIRED"
}

Write-Host "PRIVILEGED dedicated-service ACL update"
$updatedDescriptor = Add-OperatorAce $dedicatedDescriptor $operatorSid
if ($updatedDescriptor -ne $dedicatedDescriptor) {
    & sc.exe sdset $DedicatedName $updatedDescriptor | Out-Host
    if ($LASTEXITCODE -ne 0) {
        Fail "SERVICE_ACL_UPDATE_FAILED"
    }
}

$verifiedDedicated = Get-ServiceDescriptor $DedicatedName
$verifiedProtected = Get-ServiceDescriptor $ProtectedName
if (-not (Test-OperatorAce $verifiedDedicated $operatorSid)) {
    Fail "SERVICE_ACL_VERIFY_FAILED"
}
if (-not (Test-PreservedAces $dedicatedDescriptor $verifiedDedicated)) {
    Fail "SERVICE_ACL_VERIFY_FAILED"
}
if (-not (Test-SameDacl $protectedDescriptor $verifiedProtected)) {
    Fail "PROTECTED_SERVICE_MODIFIED"
}
Assert-ProtectedService
Show-Service $DedicatedName
Show-Service $ProtectedName
Write-Host "TEST_SERVICE_SETUP_APPLIED"
exit 0
