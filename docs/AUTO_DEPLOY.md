# Automatic Azure deployment

Deployment is **opt-in** in this public portfolio copy. Ordinary pushes run offline tests. The deploy job is skipped until repository variable `AZURE_DEPLOY_ENABLED` is set to `true`.

Configure these GitHub Actions repository variables for resources you control:

- `AZURE_CLIENT_ID`: the deployment identity's client ID
- `AZURE_TENANT_ID`: its tenant ID
- `AZURE_SUBSCRIPTION_ID`: the subscription containing the app
- `AZURE_REGISTRY`: the Container Registry name
- `AZURE_RESOURCE_GROUP`: the resource group

Provision the API (`aotimeline-api`) and UI (`aotimeline-ui`) with `scripts/deploy_azure.ps1`, or adjust `scripts/update_azure_images.py` for your app names. Configure a federated credential on your Azure identity using the exact subject GitHub presents for **your repository** and `main`; some GitHub subjects include immutable owner/repository IDs. Use issuer `https://token.actions.githubusercontent.com` and audience `api://AzureADTokenExchange`. Give the identity the scoped permissions needed to push the image and update these apps.

Set OpenRouter, Pinecone, OCR credentials, the app password, and API token in Azure's app secret/environment configuration. Do not commit them or put them in repository variables.

When enabled, pushes to `main` run tests, build a Linux Docker image tagged with the commit SHA, push to ACR, then update API and UI in sequence. The update script changes the image and creates a fresh revision suffix while preserving existing environment configuration, secrets, and storage mounts. It waits for the requested revisions and checks Streamlit's health endpoint. Perform a case-generation/Q&A smoke test separately.

A failed UI update can leave the API on the newer image. Inspect the Actions logs before retrying. The original team's identity trust and Azure resources are not configured for this copy.
