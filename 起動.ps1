# 音声準備システム起動スクリプト
# このファイルのパスを環境に合わせて変更してください

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $scriptDir
python gui_app.py
