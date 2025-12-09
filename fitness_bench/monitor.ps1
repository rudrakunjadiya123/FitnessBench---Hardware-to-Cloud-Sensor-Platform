param(
    [string]$Port = 'COM5',
    [int]$DurationSeconds = 0,
    [switch]$NoDtr,
    [ValidateSet('?')][string]$Send = '?'
)

$serial = [System.IO.Ports.SerialPort]::new($Port, 115200)
$serial.DtrEnable = -not $NoDtr
$serial.RtsEnable = $true

try {
    $serial.Open()
    Start-Sleep -Milliseconds 300
    $serial.Write($Send)
    Write-Host "Monitoring $Port at 115200 baud. Sent $Send. Press Ctrl+C to stop."
    $deadline = if ($DurationSeconds -gt 0) { [DateTime]::UtcNow.AddSeconds($DurationSeconds) } else { [DateTime]::MaxValue }

    while ([DateTime]::UtcNow -lt $deadline) {
        $output = $serial.ReadExisting()
        if ($output.Length -gt 0) { Write-Host -NoNewline $output }
        Start-Sleep -Milliseconds 100
    }
}
finally {
    if ($serial.IsOpen) { $serial.Close() }
    $serial.Dispose()
}
