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
  [Parameter(Mandatory = $true)][int]$AppPid,
  [Parameter(Mandatory = $true)][string]$Version
)

$ErrorActionPreference = 'Stop'
$updatesDir = Join-Path $Install 'data\updates'
$backupApp = Join-Path $updatesDir 'backup-app'
$backupData = Join-Path $updatesDir 'backup-data'
$pendingMark = Join-Path $updatesDir '.updated_pending'
$okMark = Join-Path $updatesDir '.updated_ok'

function Log([string]$message) {
  $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $message
  Add-Content -Path (Join-Path $updatesDir 'update.log') -Value $line -Encoding utf8
  Write-Output $line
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
  # Файлы могут быть прихвачены ребёнком WebView2/антивирусом: 3×5 с.
  for ($i = 1; $i -le $attempts; $i++) {
    try { Move-Item -LiteralPath $source -Destination $dest -Force; return $true }
    catch {
      Log ("Попытка {0}: не удалось переместить {1}: {2}" -f $i, $source, $_.Exception.Message)
      Start-Sleep -Seconds 5
    }
  }
  return $false
}

New-Item -ItemType Directory -Path $updatesDir -Force | Out-Null
Log "Апдейтер: установка версии $Version из $Staged в $Install"

# 1) Ждём выхода приложения.
if (-not (Wait-ProcessExit $AppPid 60)) {
  Log "Приложение (pid $AppPid) не завершилось за 60 с — установка отменена."
  exit 2
}
# Дети (msedgewebview2) могут держать файлы пару секунд после смерти родителя.
Start-Sleep -Seconds 5

$stagedExe = Join-Path $Staged 'VeryBadYoutubeDownloader.exe'
if (-not (Test-Path $stagedExe)) {
  Log "В staged нет VeryBadYoutubeDownloader.exe — установка отменена."
  exit 3
}

# 2) Обязательный бэкап настроек/истории до замены сборки.
$dataDir = Join-Path $Install 'data'
if (-not (Test-Path $dataDir)) {
  Log "Папка data отсутствует — обновление отменено."
  exit 4
}
if (Test-Path $backupData) { Remove-Item $backupData -Recurse -Force }
New-Item -ItemType Directory -Path $backupData -Force | Out-Null
try {
  Get-ChildItem -LiteralPath $dataDir -File -Force |
    Where-Object { $_.Name -match '\.(json|txt)$' -or $_.Name -like '*cookies*' } |
    Copy-Item -Destination $backupData -Force -ErrorAction Stop
} catch {
  Log ("Бэкап данных не удался, обновление отменено: {0}" -f $_.Exception.Message)
  Remove-Item $backupData -Recurse -Force -ErrorAction SilentlyContinue
  exit 4
}

# Бэкап текущей сборки.
if (Test-Path $backupApp) { Remove-Item $backupApp -Recurse -Force }
New-Item -ItemType Directory -Path $backupApp -Force | Out-Null
$exe = Join-Path $Install 'VeryBadYoutubeDownloader.exe'
$internal = Join-Path $Install '_internal'
if (-not (Test-Path $exe)) {
  Log "В папке установки нет exe — установка отменена."
  exit 3
}
if (-not (Move-WithRetry $exe (Join-Path $backupApp 'VeryBadYoutubeDownloader.exe'))) {
  Log "Не удалось забрать старый exe — откат не требуется, выходим."
  exit 4
}
$appRolledBack = $false
if (Test-Path $internal) {
  if (-not (Move-WithRetry $internal (Join-Path $backupApp '_internal'))) {
    Log "Не удалось забрать _internal — возвращаем exe на место."
    Move-Item -Path (Join-Path $backupApp 'VeryBadYoutubeDownloader.exe') -Destination $exe -Force
    exit 4
  }
}

# 3) Перенос новой сборки.
try {
  Get-ChildItem -LiteralPath $Staged -Force |
    Where-Object { $_.Name -notin @('data', 'logs') } |
    Copy-Item -Destination $Install -Recurse -Force -ErrorAction Stop
} catch {
  Log ("Перенос новой сборки не удался: {0} — откат." -f $_.Exception.Message)
  $appRolledBack = $true
}

# 4) Валидация новой сборки.
if (-not $appRolledBack) {
  $newExe = Join-Path $Install 'VeryBadYoutubeDownloader.exe'
  $changelog = Join-Path $Install '_internal\CHANGELOG.md'
  if (-not (Test-Path $newExe)) {
    Log "После переноса нет exe — откат."
    $appRolledBack = $true
  } elseif (-not (Test-Path $changelog)) {
    Log "После переноса нет _internal\CHANGELOG.md — откат."
    $appRolledBack = $true
  } else {
    $header = Get-Content -LiteralPath $changelog -TotalCount 5 -ErrorAction SilentlyContinue
    if (-not ($header -match [regex]::Escape("[$Version]"))) {
      Log ("В заголовке CHANGELOG нет версии [{0}] — откат." -f $Version)
      $appRolledBack = $true
    }
  }
}

if ($appRolledBack) {
  Log "Откат: восстанавливаем прежнюю сборку из бэкапа."
  $oldExe = Join-Path $backupApp 'VeryBadYoutubeDownloader.exe'
  $oldInternal = Join-Path $backupApp '_internal'
  if (Test-Path $exe) { Remove-Item $exe -Recurse -Force -ErrorAction SilentlyContinue }
  if (Test-Path $internal) { Remove-Item $internal -Recurse -Force -ErrorAction SilentlyContinue }
  Move-Item -Path $oldExe -Destination $exe -Force
  if (Test-Path $oldInternal) { Move-Item -Path $oldInternal -Destination $internal -Force }
  Log "Откат завершён, перезапускаем прежнюю версию."
  Start-Process -FilePath $exe -WorkingDirectory $Install
  exit 5
}

# 5) Помечаем установку и запускаем новое приложение.
Set-Content -Path $pendingMark -Value $Version -Encoding ascii
Remove-Item $Staged -Recurse -Force -ErrorAction SilentlyContinue
Log "Сборка $Version установлена, запускаем приложение."
Start-Process -FilePath (Join-Path $Install 'VeryBadYoutubeDownloader.exe') -WorkingDirectory $Install

# 6) Ждём подтверждения от приложения (updater.mark_updated_ok).
$deadline = (Get-Date).AddSeconds(120)
while ((Get-Date) -lt $deadline) {
  if (Test-Path $okMark) {
    Log "Обновление подтверждено приложением — удаляем бэкапы."
    Remove-Item $backupApp -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item $backupData -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item $okMark -Force -ErrorAction SilentlyContinue
    Log "Готово."
    exit 0
  }
  Start-Sleep -Seconds 2
}
Log "Подтверждение за 120 с не пришло — бэкапы сохранены в $updatesDir."
exit 6
