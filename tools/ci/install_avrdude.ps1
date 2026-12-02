# Install the upstream Windows dry-run backend into the disposable runner directory.
param([Parameter(Mandatory)][string]$Destination)
$ErrorActionPreference = 'Stop'
$archive = Join-Path $Destination 'avrdude-v8.1-windows-x64.zip'
$url = 'https://github.com/avrdudes/avrdude/releases/download/v8.1/avrdude-v8.1-windows-x64.zip'
$expectedHash = 'e4d571d81fee3387d51bfdedd0b6565e4c201e974101cac2caec7adfd6201da3'
New-Item -ItemType Directory -Force $Destination | Out-Null
Invoke-WebRequest -Uri $url -OutFile $archive
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash -ne $expectedHash) {
    throw 'The AVRDUDE archive did not match the upstream release digest.'
}
Expand-Archive -LiteralPath $archive -DestinationPath $Destination -Force
$executable = (Get-Item -LiteralPath (Join-Path $Destination 'avrdude.exe')).FullName
if ($env:GITHUB_ENV) {
    "A7_AVRDUDE=$executable" >> $env:GITHUB_ENV
}
Write-Output $executable
