<!-- Pull requests, their branches and every commit in them are public, including your Git name and email.
Leave out credentials, account names, private paths, raw logs, run folders and designs you may not publish.
For a security fix, follow SECURITY.md before you push anything. -->

## What changes and why



## How it was checked

<!-- Give the commands and results. Say which are simulations.
For a simulation, add the version, the public example and the image_id of the result. -->

- [ ] `uv run python -m unittest discover -s tests`
- [ ] `node tests/client.mjs`, if browser code changed
- [ ] The matching tests with `TEST_EDA=1`, if an evaluator, simulation or layout flow changed
- [ ] Studio opened in English and Spanish, if a page changed

## What was not checked



## For a new or changed evaluator

<!-- Delete this part if it does not apply. -->

| Design | Expected | Result |
| --- | --- | --- |
| Starting design | | |
| Wrong design | fail | |
| Design that tries to cheat | fail | |

Score of the starting design before and after, if the measurement changed:

## Origin and privacy

- [ ] I read the full diff, the commit messages and the author name and email, and all of it may be public
- [ ] I may publish this work under Apache-2.0, and it contains nothing covered by a foundry or employer agreement
- [ ] Adapted material is named here with its license, and is in `THIRD_PARTY.md`
- [ ] Parts written by a model, and how I checked them, are named here, or there are none
