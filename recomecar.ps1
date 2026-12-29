# Recomeca do zero sem apagar nada: guarda tudo em uma pasta antiga e
# devolve os scans originais para a Entrada, para serem lidos de novo.
$ErrorActionPreference = "Stop"
$programa = Join-Path $env:LOCALAPPDATA "NotasAssinadas"
$movidos = @()
$antiga = $null
try {
    $pasta = (Get-Content (Join-Path $programa "config.json") -Raw | ConvertFrom-Json).pasta
    if (-not (Test-Path (Join-Path $pasta "registro.db"))) { throw "Nao encontrei notas em $pasta." }
    if (-not (Select-String -Path (Join-Path (Join-Path $programa "notas") "arquivo.py") -Pattern "CLIENTE_NOVO" -Quiet)) {
        throw "Rode primeiro o INSTALAR.bat desta versao nova."
    }
    $abertos = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -like "*notas.app*" }
    if ($abertos) { throw "O programa esta aberto. Clique em Sair nele e tente de novo." }

    Write-Host "Vou recomecar do zero. Nada sera apagado:"
    Write-Host " - as pastas e planilhas atuais vao para uma pasta antiga;"
    Write-Host " - todos os scans serao lidos de novo."
    if ((Read-Host "Digite SIM para continuar") -ne "SIM") { Write-Host "Cancelado. Nada mudou."; exit 0 }

    $antiga = "$pasta-antiga-" + (Get-Date -Format "yyyy-MM-dd_HHmmss")
    New-Item -ItemType Directory -Path $antiga | Out-Null
    # a pasta Entrada fica no lugar: a impressora aponta para ela
    foreach ($item in Get-ChildItem -LiteralPath $pasta -Force | Where-Object { $_.Name -ne "Entrada" }) {
        Move-Item -LiteralPath $item.FullName -Destination $antiga
        $movidos += $item.Name
    }
} catch {
    foreach ($nome in $movidos) { Move-Item -LiteralPath (Join-Path $antiga $nome) -Destination $pasta }
    if ($antiga -and (Test-Path $antiga) -and -not (Get-ChildItem -LiteralPath $antiga -Force)) { Remove-Item -LiteralPath $antiga }
    Write-Host ""
    Write-Host "Parou, e tudo ficou como estava: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Se houver planilha ou nota aberta, feche e tente de novo."
    exit 1
}
try {
    $scans = @(Get-ChildItem -LiteralPath (Join-Path $antiga "Originais") -File)
    foreach ($s in $scans) { Copy-Item -LiteralPath $s.FullName -Destination (Join-Path $pasta "Entrada") }
    Write-Host ""
    Write-Host "Pronto! $($scans.Count) scan(s) voltaram para a Entrada." -ForegroundColor Green
    Write-Host "O que existia antes esta em $antiga"
    Start-Process -FilePath (Join-Path $programa ".venv\Scripts\pythonw.exe") -ArgumentList "-m notas.app" -WorkingDirectory $programa
} catch {
    Write-Host "Suas notas antigas estao guardadas em $antiga, mas algo falhou: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Copie os arquivos de $antiga\Originais para $pasta\Entrada e abra o programa."
    exit 1
}
