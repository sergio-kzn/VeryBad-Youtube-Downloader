# Транзакционная установка обновления VeryBad Youtube Downloader.
# Запускается апдейтером (updater.handoff) ПОСЛЕ выхода приложения:
#   1) ждёт смерти процесса приложения (+ пауза для детей WebView2);
#   2) бэкап exe/_internal (move на тот же том) и данных пользователя;
#   3) переносит staged-сборку в папку установки (data/ и logs/ не трогает);
#   4) проверяет версию по CHANGELOG — при провале откатывает бэкап;
#   5) запускает приложение и ждёт .updated_ok (пишет updater.mark_updated_ok)
#      до 120 с, чтобы удалить бэкапы; при таймауте бэкапы остаются.
# Лог: data\updates\update.log. Никогда не меняет data/*.json.
param(
  [Parameter(Mandatory = $true)][string]$Staged,
  [Parameter(Mandatory = $true)][string]$Install,
  [Parameter(Mandatory = $true, ParameterSetName = 'Update')][int]$AppPid,
  [Parameter(Mandatory = $true, ParameterSetName = 'Local')][switch]$LocalInstall,
  [Parameter(Mandatory = $true)][string]$Version
)

$ErrorActionPreference = 'Stop'
$updatesDir = Join-Path $Install 'data\updates'
$transaction = Join-Path $updatesDir ('backup-' + [guid]::NewGuid())
$backupApp = Join-Path $transaction 'app'
$backupData = Join-Path $transaction 'data'
$pendingMark = Join-Path $updatesDir '.updated_pending'
$okMark = Join-Path $updatesDir '.updated_ok'

function Log([string]$message) {
  $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $message
  try { Add-Content -LiteralPath (Join-Path $updatesDir 'update.log') -Value $line -Encoding utf8 }
  catch { [Console]::Error.WriteLine($_.Exception.Message) }
  if ($LocalInstall) { Write-Host $line }
}

function Wait-ProcessExit([int]$procId, [int]$timeoutSec) {
  $deadline = (Get-Date).AddSeconds($timeoutSec)
  while ((Get-Date) -lt $deadline) {
    if (-not (Get-Process -Id $procId -ErrorAction SilentlyContinue)) { return $true }
    Start-Sleep -Milliseconds 500
  }
  return -not (Get-Process -Id $procId -ErrorAction SilentlyContinue)
}

function Move-WithRetry([string]$source, [string]$dest, [int]$attempts = 5) {
  # Файлы могут быть прихвачены ребёнком WebView2/антивирусом.
  for ($i = 1; $i -le $attempts; $i++) {
    try { Move-Item -LiteralPath $source -Destination $dest -Force; return $true }
    catch {
      Log ("Попытка {0}: не удалось переместить {1}: {2}" -f $i, $source, $_.Exception.Message)
      if ($i -lt $attempts) { Start-Sleep -Seconds 5 }
    }
  }
  return $false
}

if ($LocalInstall) {
  if (Get-Process -Name VeryBadYoutubeDownloader -ErrorAction SilentlyContinue) {
    throw 'Close VeryBadYoutubeDownloader before installing.'
  }
} else {
  if (-not (Wait-ProcessExit $AppPid 60)) {
    Log "Приложение не завершилось за 60 с — установка отменена."
    exit 2
  }
  Start-Sleep -Seconds 5  # Дождаться выхода дочерних процессов WebView2.
}

$exe = Join-Path $Install 'VeryBadYoutubeDownloader.exe'
$internal = Join-Path $Install '_internal'
$oldExe = Join-Path $backupApp 'VeryBadYoutubeDownloader.exe'
$oldInternal = Join-Path $backupApp '_internal'
$stagedExe = Join-Path $Staged 'VeryBadYoutubeDownloader.exe'
$stagedInternal = Join-Path $Staged '_internal'
$hadExe = Test-Path -LiteralPath $exe -PathType Leaf
if (-not (Test-Path -LiteralPath $stagedExe -PathType Leaf) -or
    -not (Test-Path -LiteralPath $stagedInternal -PathType Container) -or
    (-not $hadExe -and -not $LocalInstall)) {
  Log 'Не найдены обязательные файлы приложения.'
  exit 3
}

# Отдельный каталог на каждую установку: не затираем неподтверждённые бэкапы.
New-Item -ItemType Directory -Path $backupApp -Force | Out-Null
Log "Установка $Version из $Staged в $Install. Резервная копия: $transaction"
if (-not $LocalInstall) {
  foreach ($marker in @($pendingMark, $okMark)) {
    if (Test-Path -LiteralPath $marker) { Remove-Item -LiteralPath $marker -Force }
  }
}
New-Item -ItemType Directory -Path $backupData -Force | Out-Null
try {
  Get-ChildItem -LiteralPath (Join-Path $Install 'data') -File -Force |
    Where-Object { $_.Name -match '\.(json|txt)$' -or $_.Name -like '*cookies*' } |
    Copy-Item -Destination $backupData -Force
} catch {
  Log "Бэкап данных не удался: $_"
  Remove-Item -LiteralPath $transaction -Recurse -Force
  exit 4
}

if ($hadExe -and -not (Move-WithRetry $exe $oldExe)) {
  Log 'Не удалось переместить старый exe. Установка отменена.'
  exit 4
}
if ((Test-Path -LiteralPath $internal) -and -not (Move-WithRetry $internal $oldInternal)) {
  if ($hadExe) { Move-Item -LiteralPath $oldExe -Destination $exe }
  Log 'Не удалось переместить _internal. Установка отменена.'
  exit 4
}

# Заменяем только файлы сборки. Не смешиваем старый и новый _internal.
try {
  Copy-Item -LiteralPath $stagedExe -Destination $exe
  Copy-Item -LiteralPath $stagedInternal -Destination $internal -Recurse -Force
  $changelog = Join-Path $internal 'CHANGELOG.md'
  $header = Get-Content -LiteralPath $changelog -TotalCount 5 -Encoding utf8 |
    Where-Object { $_ -match '^## \[' } | Select-Object -First 1
  if (-not $header -or -not $header.StartsWith("## [$Version]")) {
    throw "Версия CHANGELOG не совпадает с $Version"
  }
  if (-not $LocalInstall) {
    Set-Content -LiteralPath $pendingMark -Value $Version -Encoding ascii
    Start-Process -FilePath $exe -WorkingDirectory $Install
  }
} catch {
  Log "Ошибка установки: $_. Восстанавливаем прежнюю сборку."
  if (-not $LocalInstall) { Remove-Item -LiteralPath $pendingMark -Force -ErrorAction SilentlyContinue }
  if (Test-Path -LiteralPath $exe) { Remove-Item -LiteralPath $exe -Force }
  if (Test-Path -LiteralPath $internal) { Remove-Item -LiteralPath $internal -Recurse -Force }
  if ($hadExe) { Move-Item -LiteralPath $oldExe -Destination $exe }
  if (Test-Path -LiteralPath $oldInternal) { Move-Item -LiteralPath $oldInternal -Destination $internal }
  Log 'Откат завершён.'
  if (-not $LocalInstall) { Start-Process -FilePath $exe -WorkingDirectory $Install }
  exit 5
}

# Локальная установка не удаляет dist и не запускает приложение.
if ($LocalInstall) {
  Remove-Item -LiteralPath $transaction -Recurse -Force
  exit 0
}
Remove-Item -LiteralPath $Staged -Recurse -Force -ErrorAction SilentlyContinue
Log "Сборка $Version установлена. Ждём подтверждения запуска."
$deadline = (Get-Date).AddSeconds(120)
while ((Get-Date) -lt $deadline) {
  $confirmed = Get-Content -LiteralPath $okMark -Raw -Encoding utf8 -ErrorAction SilentlyContinue
  if ($confirmed -and $confirmed.Trim() -ceq $Version) {
    Log 'Обновление подтверждено приложением — удаляем бэкапы.'
    Remove-Item -LiteralPath $transaction -Recurse -Force
    Remove-Item -LiteralPath $okMark -Force
    exit 0
  }
  Start-Sleep -Seconds 2
}
Log "Подтверждение за 120 с не пришло — бэкапы сохранены в $transaction."
exit 6
