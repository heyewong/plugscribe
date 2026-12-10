# Publish the Windows installer staged by the ci.ps1 pipeline step. The token is
# supplied only by a protected Woodpecker secret; never print or commit it.
$ErrorActionPreference = 'Stop'

if (-not $env:FORGEJO_RELEASE_TOKEN) { throw 'FORGEJO_RELEASE_TOKEN is required' }
if (-not $env:CI_COMMIT_SHA) { throw 'CI_COMMIT_SHA is required' }
if (-not $env:CI_PIPELINE_NUMBER) { throw 'CI_PIPELINE_NUMBER is required' }

$Tag = if ($env:CI_COMMIT_TAG) { $env:CI_COMMIT_TAG } elseif ($env:PLUGSCRIBE_RELEASE_TAG) { $env:PLUGSCRIBE_RELEASE_TAG } else { '' }
if ($Tag -notmatch '^v\d+\.\d+\.\d+(-[A-Za-z]+\.\d+)?$') {
  throw 'A release tag is required (CI_COMMIT_TAG or PLUGSCRIBE_RELEASE_TAG).'
}

$Commit = $env:CI_COMMIT_SHA.ToLowerInvariant()
$Version = $Tag.Substring(1)
$IsPrerelease = $Tag.Substring(1) -match '-'
$Channel = if ($IsPrerelease) { ($Tag.Substring(1) -split '-', 2)[1].Split('.')[0] } else { 'stable' }
$WorkRoot = if ($env:PLUGSCRIBE_WORK_ROOT) { $env:PLUGSCRIBE_WORK_ROOT } else { Join-Path $env:USERPROFILE 'plugscribe-work' }
$ArtifactRoot = if ($env:PLUGSCRIBE_CI_ARTIFACTS) { $env:PLUGSCRIBE_CI_ARTIFACTS } else { Join-Path $WorkRoot 'ci-artifacts' }
$ArtifactDir = Join-Path $ArtifactRoot ("windows/{0}-{1}" -f $env:CI_PIPELINE_NUMBER, $Commit)

$Installer = Get-Item (Join-Path $ArtifactDir "PlugScribe-$Version-windows-x64.exe") -ErrorAction SilentlyContinue
if (-not $Installer) { throw "release asset is missing in $ArtifactDir" }

$ApiRoot = if ($env:FORGEJO_API_ROOT) { $env:FORGEJO_API_ROOT } else { throw 'FORGEJO_API_ROOT is required' }
$Repository = if ($env:FORGEJO_REPOSITORY) { $env:FORGEJO_REPOSITORY } else { throw 'FORGEJO_REPOSITORY is required' }
$Body = "Windows x64 and macOS (Apple Silicon and Intel) $Channel release. Installers are unsigned; the operating system may require a manual confirmation before opening."
$Headers = @{ Authorization = "token $($env:FORGEJO_RELEASE_TOKEN)"; Accept = 'application/json' }

$Release = $null
try {
  $Release = Invoke-RestMethod -Method Get -Uri "$ApiRoot/repos/$Repository/releases/tags/$Tag" -Headers $Headers
} catch {
  $Release = $null
}

if (-not $Release) {
  $Payload = @{ tag_name = $Tag; target_commitish = $env:CI_COMMIT_SHA; name = "PlugScribe $Tag"; body = $Body; prerelease = $IsPrerelease } | ConvertTo-Json
  $Release = Invoke-RestMethod -Method Post -Uri "$ApiRoot/repos/$Repository/releases" -Headers $Headers -ContentType 'application/json' -Body $Payload
} else {
  $Payload = @{ body = $Body; prerelease = $IsPrerelease } | ConvertTo-Json
  $Release = Invoke-RestMethod -Method Patch -Uri "$ApiRoot/repos/$Repository/releases/$($Release.id)" -Headers $Headers -ContentType 'application/json' -Body $Payload
}

$AssetName = $Installer.Name
if ($Release.assets | Where-Object { $_.name -eq $AssetName }) {
  Write-Host "release asset already present: $AssetName"
  exit 0
}

Add-Type -AssemblyName System.Net.Http
$Client = New-Object System.Net.Http.HttpClient
$Client.Timeout = [System.TimeSpan]::FromMinutes(30)
$Client.DefaultRequestHeaders.Authorization = New-Object System.Net.Http.Headers.AuthenticationHeaderValue('token', $env:FORGEJO_RELEASE_TOKEN)
$Client.DefaultRequestHeaders.Accept.Add((New-Object System.Net.Http.Headers.MediaTypeWithQualityHeaderValue('application/json')))

$Stream = [System.IO.File]::OpenRead($Installer.FullName)
try {
  $Content = New-Object System.Net.Http.MultipartFormDataContent
  $FileContent = New-Object System.Net.Http.StreamContent($Stream)
  $FileContent.Headers.ContentType = [System.Net.Http.Headers.MediaTypeHeaderValue]::Parse('application/octet-stream')
  $Content.Add($FileContent, 'attachment', $AssetName)
  $Response = $Client.PostAsync("$ApiRoot/repos/$Repository/releases/$($Release.id)/assets?name=$AssetName", $Content).Result
  if (-not $Response.IsSuccessStatusCode) {
    $Detail = $Response.Content.ReadAsStringAsync().Result
    throw "release asset upload failed: $($Response.StatusCode) $Detail"
  }
} finally {
  $Stream.Dispose()
  $Client.Dispose()
}

$Verified = Invoke-RestMethod -Method Get -Uri "$ApiRoot/repos/$Repository/releases/$($Release.id)" -Headers $Headers
$Match = $Verified.assets | Where-Object { $_.name -eq $AssetName -and $_.size -eq $Installer.Length }
if (-not $Match) { throw 'release asset upload could not be verified' }
Write-Host "release asset published: $AssetName"
