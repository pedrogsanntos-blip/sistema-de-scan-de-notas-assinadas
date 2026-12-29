# Instala o programa Notas Assinadas para o usuario atual do Windows.
$ErrorActionPreference = "Stop"
$origem  = $PSScriptRoot
$destino = Join-Path $env:LOCALAPPDATA "NotasAssinadas"
$pasta   = "C:\Notas"

function Passo($texto) { Write-Host ""; Write-Host "==> $texto" -ForegroundColor Green }

function Achar-Python {
    $locais = @("$env:LOCALAPPDATA\Programs\Python\Python312\python.exe", "$env:ProgramFiles\Python312\python.exe")
    foreach ($l in $locais) { if (Test-Path $l) { return $l } }
    return $null
}

function Achar-Tesseract {
    $locais = @("$env:ProgramFiles\Tesseract-OCR\tesseract.exe", "$env:LOCALAPPDATA\Programs\Tesseract-OCR\tesseract.exe")
    foreach ($l in $locais) { if (Test-Path $l) { return $l } }
    return $null
}

function Instalar-Pacote($id) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "O instalador do Windows (winget) nao foi encontrado. Atualize o 'Instalador de Aplicativo' na Microsoft Store e tente de novo."
    }
    & winget install --id $id --exact --source winget --silent --accept-package-agreements --accept-source-agreements | Out-Host
}

function Conferir-Saida($texto) { if ($LASTEXITCODE -ne 0) { throw $texto } }

try {
    if (Test-Path "$destino\.venv\Scripts\pythonw.exe") {
        $abertos = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -like "*notas.app*" }
        if ($abertos) { throw "O programa Notas Assinadas esta aberto. Clique em Sair nele e rode a instalacao de novo." }
    }

    Passo "Verificando o Python"
    $python = Achar-Python
    if (-not $python) { Instalar-Pacote "Python.Python.3.12"; $python = Achar-Python }
    if (-not $python) { throw "Nao consegui instalar o Python 3.12." }

    Passo "Verificando o leitor de texto (Tesseract)"
    if (-not (Achar-Tesseract)) { Instalar-Pacote "UB-Mannheim.TesseractOCR" }
    if (-not (Achar-Tesseract)) { throw "Nao consegui instalar o Tesseract." }

    Passo "Copiando o programa"
    New-Item -ItemType Directory -Force -Path $destino, $pasta, "$pasta\Entrada" | Out-Null
    foreach ($item in "notas", "tessdata", "requirements.txt", "LEIA-ME.txt") {
        Copy-Item -Path (Join-Path $origem $item) -Destination $destino -Recurse -Force
    }
    if (-not (Test-Path "$destino\config.json")) {
        Set-Content -Path "$destino\config.json" -Encoding UTF8 -Value (@{ pasta = $pasta } | ConvertTo-Json)
    }

    Passo "Instalando os componentes (pode demorar alguns minutos)"
    & $python -m venv "$destino\.venv";  Conferir-Saida "Falha ao preparar o Python."
    & "$destino\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check --only-binary=:all: -r "$destino\requirements.txt"
    Conferir-Saida "Falha ao baixar os componentes. Verifique a internet e tente de novo."
    Push-Location $destino
    try { & "$destino\.venv\Scripts\python.exe" -c "import notas.app; from notas import ocr; ocr.executavel()" } finally { Pop-Location }
    Conferir-Saida "O programa foi copiado, mas nao abriu."

    Passo "Criando os atalhos e o horario de sabado"
    $pythonw = "$destino\.venv\Scripts\pythonw.exe"
    $shell = New-Object -ComObject WScript.Shell
    $atalhos = @(
        @{ Local = [Environment]::GetFolderPath("Desktop"); Args = "-m notas.app" },
        @{ Local = [Environment]::GetFolderPath("Startup"); Args = "-m notas.app --minimizado" })
    foreach ($a in $atalhos) {
        $s = $shell.CreateShortcut((Join-Path $a.Local "Notas Assinadas.lnk"))
        $s.TargetPath = $pythonw; $s.Arguments = $a.Args; $s.WorkingDirectory = $destino; $s.Save()
    }
    # abre o programa no sabado as 12h, caso alguem tenha fechado
    $acao = New-ScheduledTaskAction -Execute $pythonw -Argument "-m notas.app" -WorkingDirectory $destino
    $hora = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Saturday -At "12:00"
    $conf = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
    Register-ScheduledTask -TaskName "Notas Assinadas - sabado 12h" -Action $acao -Trigger $hora -Settings $conf -Force | Out-Null

    Start-Process -FilePath $pythonw -ArgumentList "-m notas.app" -WorkingDirectory $destino
    Write-Host ""
    Write-Host "Pronto! O programa abriu e ha um atalho na area de trabalho." -ForegroundColor Green
    Write-Host "As notas ficam em $pasta. Configure a impressora para escanear em $pasta\Entrada."
} catch {
    Write-Host ""
    Write-Host "A instalacao parou: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
