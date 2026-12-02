# Cria o atalho "Painel SmallTV" na Area de Trabalho, com o icone do programa.
$dir    = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $dir 'SmallTV_Painel.pyw'
$icon   = Join-Path $dir 'painel.ico'

$exe = (Get-Command pyw.exe -ErrorAction SilentlyContinue).Source
$arguments = ''
if ($exe) {
    $arguments = '-3 "' + $script + '"'
} else {
    $exe = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
    if ($exe) { $arguments = '"' + $script + '"' }
}
if (-not $exe) {
    Write-Host 'Python nao encontrado. Abra o Abrir_Painel.bat primeiro para instalar.'
    exit 1
}

$lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Painel SmallTV.lnk'
$sh  = New-Object -ComObject WScript.Shell
$s   = $sh.CreateShortcut($lnk)
$s.TargetPath       = $exe
$s.Arguments        = $arguments
$s.WorkingDirectory = $dir
$s.IconLocation     = $icon
$s.Description      = 'Painel SmallTV'
$s.Save()
Write-Host "Atalho criado na Area de Trabalho: $lnk"
