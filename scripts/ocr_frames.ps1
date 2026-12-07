param([Parameter(Mandatory=$true)][string]$Manifest,[Parameter(Mandatory=$true)][string]$Output)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$asTaskMethod=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetGenericArguments().Count -eq 1 -and
    $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Wait-OcrOperation($Operation,$ResultType) {
    $operationTask=$asTaskMethod.MakeGenericMethod($ResultType).Invoke($null,@($Operation))
    $operationTask.Wait()
    return $operationTask.Result
}
$request=Get-Content -LiteralPath $Manifest -Raw -Encoding UTF8 | ConvertFrom-Json
$languages=@([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object {$_.LanguageTag})
$wanted=if($request.language -eq 'en'){'en-US'}else{$request.language}
$chosen=if($languages -contains $wanted){$wanted}elseif($languages -contains 'ru'){'ru'}elseif($languages.Count){$languages[0]}else{''}
$rows=@()
if($chosen) {
    $lang=[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]::new($chosen)
    $engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
    foreach($frame in $request.frames) {
        $file=Wait-OcrOperation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($frame.path)) ([Windows.Storage.StorageFile])
        $stream=Wait-OcrOperation ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        try {
            $decoder=Wait-OcrOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $bitmap=Wait-OcrOperation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
            try {
                $recognized=Wait-OcrOperation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
                $rows+=@{at=$frame.at;path=$frame.path;text=$recognized.Text;lines=@($recognized.Lines | ForEach-Object {$_.Text})}
            } finally {$bitmap.Dispose()}
        } finally {$stream.Dispose()}
    }
}
$value=@{engine='Windows.Media.Ocr';requested_language=$request.language;engine_language=$chosen;
    requested_language_installed=($wanted -eq $chosen);available_languages=$languages;frames=$rows;
    status=if($chosen){'candidate_evidence'}else{'unavailable'};
    limitation='OCR is a candidate transcription of the saved image, not verified mathematical or scientific content.'}
[System.IO.File]::WriteAllText($Output,($value | ConvertTo-Json -Depth 10),[System.Text.UTF8Encoding]::new($false))
