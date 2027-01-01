# Security policy

## Report a problem

1. Open the repository's **Security** tab and choose **Report a vulnerability** if available.
2. If that button is not there, open a blank issue titled "Private contact needed for a security report". Write nothing else. Do not name the affected part or attach a file. Wait until a maintainer gives you a private channel.

**Keep the details out of every public place.** That includes issues, comments, pull requests, forks, branches, commit messages and public build logs. A fix can reveal the problem, so agree on a private route before you push one. If someone asks for details in a public thread, do not post them there.

## What to send privately

- The version from `uv run chip --version`, and the SHA-256 of your ZIP or wheel, or the public commit.
- Your operating system and processor, and the version of any tool involved.
- The boundary that failed, what you expected and what happened.
- The shortest steps that show it, and what an attacker would gain.
- Whether it still occurs in the latest release, if you can check without risk.

Use an included example, a made-up design and false credentials, also in a private report. Do not send real credentials, account details, another person's data, raw logs or a run folder. Test only on your own computer and accounts.

If a real credential was exposed, revoke it first. If you already posted details in public, remove them and ask for private contact as in step 2. Earlier versions and copies may remain.

## What counts

Please report these privately:

- A web page, or a request with another `Host` or `Origin`, that can read or change Studio.
- A design, task or model reply that writes outside its folder, changes the fixed evaluator or runs commands on the host.
- Network access from an evaluation container.
- A credential, account identifier or private project that reaches a provider, a log or an export without being reviewed.
- A setup script that accepts a download with the wrong checksum or revision.

A design that gets a better score than it deserves is usually a bug in an evaluator. Report it with the public **Wrong pass or measurement** form, unless it also crosses one of the boundaries above. If you are not sure, report it privately.

## Known limits

These are documented behavior, not new vulnerabilities:

- Studio has no sign-in. Any program or user on the same computer that can reach its port can use it.
- Model tools run on the host with your user rights.
- Containers reduce the damage of a mistake. They are not a safe place for hostile files.

[Security and privacy](docs/release/SECURITY_AND_PRIVACY.md) lists what leaves your computer, the protection in place and its limits. Problems in Docker, a simulator, a PDK or a model provider belong to those projects, unless Silicø uses them in an unsafe way.
