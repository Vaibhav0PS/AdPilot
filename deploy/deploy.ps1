# Build the app, push the container and create or update the stack.
#   ./deploy/deploy.ps1              (from the repository root)
# Needs Docker, the AWS CLI and a signed-in profile:  aws sso login --profile dev-aws
param(
    [string]$Profile = "dev-aws",
    [string]$Region = "ap-south-1",
    [string]$Stack = "adpilot-demo"
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Invoke-Step($what, [scriptblock]$command) {
    Write-Host "== $what"
    & $command
    if ($LASTEXITCODE -ne 0) { throw "$what failed (exit $LASTEXITCODE)" }
}

$aws = @("--profile", $Profile, "--region", $Region)
$account = aws sts get-caller-identity @aws --query Account --output text
if ($LASTEXITCODE -ne 0) { throw "Sign in first: aws sso login --profile $Profile" }

Invoke-Step "Web build" { npm run build }
Invoke-Step "Demo data (stop a running local server first; it keeps the database open)" { python scripts/demo_data.py }

# Ship the model answers recorded by local live runs, so unchanged requests cost nothing.
$recorded = ".runs/cache/adpilot-demo"
if (Test-Path $recorded) {
    Remove-Item deploy/seed-cache -Recurse -Force -ErrorAction SilentlyContinue
    Copy-Item $recorded deploy/seed-cache -Recurse
}

$registry = "$account.dkr.ecr.$Region.amazonaws.com"
$repository = "$registry/$Stack"
aws ecr describe-repositories @aws --repository-names $Stack *> $null
if ($LASTEXITCODE -ne 0) {
    Invoke-Step "Create image repository" {
        aws ecr create-repository @aws --repository-name $Stack --image-scanning-configuration scanOnPush=true | Out-Null
    }
}

$tag = Get-Date -Format "yyyyMMdd-HHmmss"
Invoke-Step "Build image" {
    docker build --platform linux/amd64 --provenance=false -f deploy/Dockerfile -t "${repository}:$tag" .
}
# Docker Desktop's credential helper on Windows cannot store an ECR token ("The stub
# received bad data"). Put the 12-hour token in a throwaway config instead, which
# Docker reads directly, and delete it after the push.
$previous = $env:DOCKER_CONFIG
$throwaway = Join-Path ([IO.Path]::GetTempPath()) "adpilot-docker-$PID"
New-Item -ItemType Directory -Force $throwaway | Out-Null
try {
    $password = aws ecr get-login-password @aws
    if ($LASTEXITCODE -ne 0) { throw "Could not get a registry token" }
    $auth = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("AWS:$password"))
    @{ auths = @{ $registry = @{ auth = $auth } } } | ConvertTo-Json -Depth 4 |
        Set-Content (Join-Path $throwaway "config.json")
    $env:DOCKER_CONFIG = $throwaway
    Invoke-Step "Push image" { docker push "${repository}:$tag" }
}
finally {
    $env:DOCKER_CONFIG = $previous
    Remove-Item $throwaway -Recurse -Force -ErrorAction SilentlyContinue
}

$digest = aws ecr describe-images @aws --repository-name $Stack --image-ids imageTag=$tag `
    --query "imageDetails[0].imageDigest" --output text
Invoke-Step "Deploy stack" {
    aws cloudformation deploy @aws --stack-name $Stack --template-file deploy/template.yaml `
        --capabilities CAPABILITY_IAM --parameter-overrides "ImageUri=$repository@$digest" --no-fail-on-empty-changeset
}
aws cloudformation describe-stacks @aws --stack-name $Stack `
    --query "Stacks[0].Outputs[?OutputKey=='Url'].OutputValue" --output text
