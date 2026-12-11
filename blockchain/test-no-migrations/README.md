Deliberately empty.

`truffle test` runs the migrations before the suite. On Ganache that is free
and gives each run a clean chain. On Sepolia it REDEPLOYS both contracts -
about 0.00215 ETH per run - and every redeploy orphans the previous pair, so
the addresses in the documentation stop matching the ones the backend uses.

Pointing --migrations_directory at this empty folder keeps `truffle test`
from deploying anything, so the smoke suite tests the contracts that are
actually live. See the test:sepolia script in package.json.
