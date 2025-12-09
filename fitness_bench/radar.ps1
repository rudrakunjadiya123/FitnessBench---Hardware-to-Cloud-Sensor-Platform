param(
    [string]$Port = 'COM5',
    [int]$SelfTestSeconds = 0
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$serial = [System.IO.Ports.SerialPort]::new($Port, 115200)
$serial.DtrEnable = $true
$serial.RtsEnable = $true
try { $serial.Open() }
catch [System.UnauthorizedAccessException] {
    $serial.Dispose()
    throw "$Port is already open in another radar window, serial monitor, or Arduino IDE. Close that window before starting radar.ps1 again."
}

$script:pending = ''
$script:distanceMm = $null
$script:lastLine = 'Waiting for readings...'
$script:lineCount = 0
$script:startedAt = [DateTime]::UtcNow

$form = [System.Windows.Forms.Form]::new()
$form.Text = "FitnessBench distance display - $Port"
$form.ClientSize = [System.Drawing.Size]::new(760, 550)
$form.BackColor = [System.Drawing.Color]::FromArgb(12, 18, 23)
$form.StartPosition = 'CenterScreen'

$status = [System.Windows.Forms.Label]::new()
$status.Dock = 'Top'
$status.Height = 64
$status.Font = [System.Drawing.Font]::new('Segoe UI', 19, [System.Drawing.FontStyle]::Bold)
$status.ForeColor = [System.Drawing.Color]::LightGreen
$status.TextAlign = 'MiddleCenter'
$status.Text = 'Waiting for sensor...'

$log = [System.Windows.Forms.TextBox]::new()
$log.Dock = 'Right'
$log.Width = 290
$log.Multiline = $true
$log.ReadOnly = $true
$log.ScrollBars = 'Vertical'
$log.BackColor = [System.Drawing.Color]::FromArgb(18, 28, 33)
$log.ForeColor = [System.Drawing.Color]::WhiteSmoke
$log.Font = [System.Drawing.Font]::new('Consolas', 10)

$plot = [System.Windows.Forms.Panel]::new()
$plot.Dock = 'Fill'
$plot.BackColor = [System.Drawing.Color]::FromArgb(12, 18, 23)

$plot.Add_Paint({
    param($sender, $eventArgs)
    $graphics = $eventArgs.Graphics
    $graphics.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $x = [int]($sender.ClientSize.Width / 2)
    $y = [int]($sender.ClientSize.Height - 48)
    $radius = [int][Math]::Min($x - 28, $y - 28)
    $beamBrush = [System.Drawing.SolidBrush]::new([System.Drawing.Color]::FromArgb(25, 25, 170, 95))
    $gridPen = [System.Drawing.Pen]::new([System.Drawing.Color]::FromArgb(55, 125, 150), 1)
    $textBrush = [System.Drawing.SolidBrush]::new([System.Drawing.Color]::LightGray)
    $dotBrush = [System.Drawing.SolidBrush]::new([System.Drawing.Color]::Lime)
    try {
        $graphics.FillPie($beamBrush, $x - $radius, $y - $radius, 2 * $radius, 2 * $radius, 250, 40)
        foreach ($mm in @(500, 1000, 1500, 2000)) {
            $r = [int]($radius * $mm / 2000)
            $graphics.DrawArc($gridPen, $x - $r, $y - $r, 2 * $r, 2 * $r, 180, 180)
            $graphics.DrawString(('{0:N1} m' -f ($mm / 1000)), $sender.Font, $textBrush, ($x + 7), ($y - $r - 18))
        }
        $graphics.DrawLine($gridPen, $x, $y, $x, $y - $radius)
        if ($null -ne $script:distanceMm) {
            $clamped = [Math]::Min([int]$script:distanceMm, 2000)
            $dotY = [int]($y - $radius * $clamped / 2000)
            $graphics.FillEllipse($dotBrush, $x - 8, $dotY - 8, 16, 16)
        }
        $graphics.DrawString('Fixed sensor - distance only', $sender.Font, $textBrush, 12, 10)
    }
    finally {
        $beamBrush.Dispose(); $gridPen.Dispose(); $textBrush.Dispose(); $dotBrush.Dispose()
    }
})

$form.Controls.Add($plot)
$form.Controls.Add($log)
$form.Controls.Add($status)

$timer = [System.Windows.Forms.Timer]::new()
$timer.Interval = 100
$timer.Add_Tick({
    if ($SelfTestSeconds -gt 0 -and ([DateTime]::UtcNow - $script:startedAt).TotalSeconds -ge $SelfTestSeconds) {
        $form.Close()
        return
    }
    try {
        $script:pending += $serial.ReadExisting()
        while (($breakAt = $script:pending.IndexOf("`n")) -ge 0) {
            $line = $script:pending.Substring(0, $breakAt).Trim()
            $script:pending = $script:pending.Substring($breakAt + 1)
            if ($line.Length -eq 0) { continue }
            $script:lineCount++
            $script:lastLine = $line
            $log.AppendText(('{0:HH:mm:ss}  {1}' -f [DateTime]::Now, $line) + [Environment]::NewLine)
            if ($line -match '^distance (\d+) mm$') {
                $script:distanceMm = [int]$Matches[1]
                $status.Text = ('{0} mm  ({1:N2} m)' -f $script:distanceMm, ($script:distanceMm / 1000))
                $status.ForeColor = [System.Drawing.Color]::LightGreen
            } elseif ($line -eq 'no echo' -or $line -eq 'invalid echo') {
                $script:distanceMm = $null
                $status.Text = if ($line -eq 'invalid echo') { 'Invalid short echo' } else { 'No echo - no valid distance' }
                $status.ForeColor = [System.Drawing.Color]::Orange
            }
            $plot.Invalidate()
        }
    } catch {
        $status.Text = 'Serial connection lost'
        $status.ForeColor = [System.Drawing.Color]::OrangeRed
        $timer.Stop()
    }
})

$form.Add_Shown({ $serial.Write('?'); $timer.Start() })
$form.Add_FormClosed({
    $timer.Stop()
    if ($serial.IsOpen) { $serial.Close() }
    $serial.Dispose()
    $timer.Dispose()
})

try { [System.Windows.Forms.Application]::Run($form) }
finally { if ($serial.IsOpen) { $serial.Close() }; $serial.Dispose() }

if ($SelfTestSeconds -gt 0) {
    Write-Output "Radar self-test read $script:lineCount lines; last: $script:lastLine"
}
