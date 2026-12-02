# Installer maintenance

Python standard library only. Ubuntu 24.04 and 26.04 LTS on amd64. Never commit secrets or real runtime files. Preserve /etc/mushroom and all existing environment credentials. Use focused unittest/build checks and Linux Docker rehearsals. Shared asset changes require updating shared-assets.json provenance and compatibility checks in the private application repository. Do not deploy applications as part of an installer update.
