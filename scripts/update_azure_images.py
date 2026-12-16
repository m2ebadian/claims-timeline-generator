"""Update existing Container Apps images while retaining configuration and storage."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen
from uuid import uuid4

API_VERSION = "2025-07-01"


def azure(*args):
    result = subprocess.run([shutil.which("az") or "az", *args, "--output", "json"], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    return json.loads(result.stdout) if result.stdout.strip() else None


def deploy_app(subscription, resource_group, name, image):
    url = (
        f"https://management.azure.com/subscriptions/{subscription}"
        f"/resourceGroups/{resource_group}/providers/Microsoft.App/containerApps/{name}"
        f"?api-version={API_VERSION}"
    )
    current = azure("rest", "--method", "get", "--url", url)
    template = current["properties"]["template"]
    containers = template["containers"]
    if len(containers) != 1:
        raise ValueError(f"{name}: expected the existing single app container")
    containers[0]["image"] = image
    # PATCH retains omitted fields, so explicitly replace the previous suffix.
    suffix = "deploy-" + uuid4().hex[:12]
    template["revisionSuffix"] = suffix
    expected_revision = f"{name}--{suffix}"
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", encoding="utf-8", delete=False) as file:
        json.dump({"properties": {"template": template}}, file)
        body = Path(file.name)
    try:
        azure("rest", "--method", "patch", "--url", url, "--body", "@" + str(body))
    finally:
        body.unlink()

    for attempt in range(60):
        current = azure("rest", "--method", "get", "--url", url)
        properties = current["properties"]
        state = properties["provisioningState"]
        if state in ("Failed", "Canceled"):
            raise RuntimeError(f"{name}: deployment {state}")
        ready = properties.get("latestReadyRevisionName")
        if (state == "Succeeded" and ready == expected_revision
                and ready == properties.get("latestRevisionName")):
            print(f"{name}: {properties['latestReadyRevisionName']} ready")
            return current
        if attempt < 59:
            time.sleep(5)
    raise TimeoutError(f"{name}: new revision did not become ready")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--subscription", required=True)
    parser.add_argument("--resource-group", required=True)
    parser.add_argument("--image", required=True)
    args = parser.parse_args(argv)
    deploy_app(args.subscription, args.resource_group, "aotimeline-api", args.image)
    ui = deploy_app(args.subscription, args.resource_group, "aotimeline-ui", args.image)
    address = "https://" + ui["properties"]["configuration"]["ingress"]["fqdn"]
    with urlopen(address + "/_stcore/health", timeout=30) as response:
        if response.status != 200 or response.read().strip() != b"ok":
            raise RuntimeError("The deployed Streamlit health check failed")
    print("Deployed:", address)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write(f"Deployed `{args.image}`\n\n[Open the app]({address})\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
