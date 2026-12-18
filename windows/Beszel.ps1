param([switch]$Manage,[switch]$CheckOnly)
$ErrorActionPreference='Stop'
$file=Join-Path $env:LOCALAPPDATA 'xizi-beszel.json'
$list=@()
if(Test-Path -LiteralPath $file){$list=@(Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json | ForEach-Object {$_})}
function Read-Setting($label,$default){
    $v=Read-Host "$label [$default]"
    if($v){return $v.Trim()}
    return $default
}
function Test-Profile($item){
    if($item.address -notmatch '^[a-z0-9][a-z0-9.-]*$' -or $item.user -notmatch '^[a-z_][a-z0-9_-]*$'){throw '地址或用户名无效'}
    foreach($number in @($item.port,$item.local,$item.remote)){
        if($number -notmatch '^\d{1,5}$' -or [int]$number -notin (1..65535)){throw '端口无效'}
    }
    if($item.key -and ($item.key -match '["\r\n]' -or !(Test-Path -LiteralPath $item.key -PathType Leaf))){throw '私钥路径无效'}
}
while($true){
    if($list.Count -eq 1 -and !$Manage){$item=$list[0];break}
    if(!$list.Count -and $CheckOnly){throw '尚未添加服务器'}
    for($i=0;$i -lt $list.Count;$i++){Write-Host "$($i+1)  $($list[$i].name)"}
    $choice=if(!$list.Count){'A'}else{Read-Host '输入编号启动，A 添加，E 编辑，D 删除，Q 退出'}
    if($choice -eq 'Q'){exit}
    if($choice -match '^\d+$' -and [int]$choice -gt 0 -and [int]$choice -le $list.Count){$item=$list[([int]$choice-1)];break}
    if($choice -notin @('A','D','E') -or $CheckOnly){continue}
    $old=$null
    if($choice -ne 'A'){
        $idx=[int](Read-Host '编号')-1
        if($idx -lt 0 -or $idx -ge $list.Count){continue}
        $old=$list[$idx]
    }
    if($choice -eq 'D'){
        if((Read-Host '确认删除此配置？y') -ne 'y'){continue}
        $list=@($list | Where-Object {$_ -ne $old})
    }else{
        if(!$old){$old=@{name='xizi';user='root';port=22;local=(8090+$list.Count);remote=8090}}
        $new=[pscustomobject]@{
            name=Read-Setting '名称' $old.name
            address=Read-Setting '服务器 IPv4 或域名' $old.address
            user=Read-Setting '用户' $old.user
            port=Read-Setting 'SSH 端口' $old.port
            remote=Read-Setting '面板端口' $old.remote
            local=Read-Setting '本地转发端口' $old.local
            key=Read-Setting '私钥完整路径，默认留空，- 清除' $old.key
        }
        if($new.key -eq '-'){$new.key=''}
        Test-Profile $new
        if($choice -eq 'E'){$list[$idx]=$new}else{$list+=$new}
    }
    ConvertTo-Json -InputObject $list | Set-Content -LiteralPath $file -Encoding UTF8
    if(!$list.Count){exit}
}
Test-Profile $item
$url="http://127.0.0.1:$($item.local)/"
$forward="127.0.0.1:$($item.local):127.0.0.1:$($item.remote)"
$target="$($item.user)@$($item.address)"
$ssh="$env:SystemRoot\System32\OpenSSH\ssh.exe"
$identity=if($item.key){' -i "' + $item.key + '"'}else{''}

function Get-BeszelTunnel {
    $listeners = @(Get-NetTCPConnection -State Listen | Where-Object {
        $_.LocalPort -eq $($item.local) -and $_.LocalAddress -in '127.0.0.1','0.0.0.0','::'
    })
    if (!$listeners.Count) { return 0 }
    if ($listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1') {
        throw '本地端口 存在非本机或多个监听，请先检查端口。'
    }
    $ownerId = $listeners[0].OwningProcess
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerId AND Name='ssh.exe'"
    $argsList = @($proc.CommandLine -split '\s+' | ForEach-Object { $_.Trim('"') })
    if ($proc.ExecutablePath -ne $ssh -or $target -notin $argsList -or
        $forward -notin $argsList -or [string]$item.port -notin $argsList) {
        throw '本地端口 已被占用，无法确认是指定的 Beszel 隧道。未打开网页或结束任何进程。'
    }
    return $ownerId
}

function Test-BeszelHealth {
    $body = & "$env:SystemRoot\System32\curl.exe" -q --noproxy '*' -fs --max-time 3 "${url}api/health"
    if ($LASTEXITCODE -ne 0) { return $false }
    try {
        $health = $body | ConvertFrom-Json
        return ($health.code -eq 200 -and $health.message -eq 'API is healthy.')
    } catch { return $false }
}

try {
    $tunnel = Get-BeszelTunnel
    if (!$tunnel) {
        if ($CheckOnly) { throw '未发现隧道，检查模式不会建立连接。' }
        Write-Host '请在 SSH 窗口完成登录。保持该窗口开启，关闭它即可断开隧道。'
        $options = "-N -T -p $($item.port)$identity -L $forward -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 $target"
        $child = Start-Process -FilePath $ssh -ArgumentList $options -PassThru
        $deadline = (Get-Date).AddMinutes(2)
        do {
            Start-Sleep -Seconds 1
            if ($child.HasExited) { throw "SSH 已退出，退出码 $($child.ExitCode)。请检查登录或网络。" }
            $tunnel = Get-BeszelTunnel
        } until ($tunnel -or (Get-Date) -ge $deadline)
        if ($tunnel -ne $child.Id) { throw '未确认新隧道。请检查 SSH 窗口，完成登录后可再次双击。' }
    }
    if (!(Test-BeszelHealth)) { throw 'SSH 隧道存在，但面板健康检查失败。请检查 Hub 或重新连接隧道。' }
    Write-Host "Beszel OK - SSH PID $tunnel - $url"
    if (!$CheckOnly) { Start-Process $url }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}
