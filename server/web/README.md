# Local report service

Call `server.web.serve(host, port, database, store)` from the serve command. Pass the path to a SQLite database file and the symbol store directory. The call blocks until stopped. Use `127.0.0.1` for local viewing. A guest upload test can bind the host address that the guest can reach. The service has no account login.

Send a capsule as described in [the capsule format](../../docs/CAPSULE.md). The response body contains the receipt ID. Open the path in the Location response header to find the faulting thread in its group. Open `/` to browse groups.

The service keeps the archive, its digest and the report in the same database transaction as the group occurrence. A replay returns the original receipt after a restart. Before the grouping package is installed, the service groups by the signal and the recorded addresses relative to the loaded modules. The direct `ingest(body, key, database)` function accepts an archive without a symbol store.

Put source files in the `sources` directory under the symbol store. Keep enough of the recorded source path to identify the file. The page tries the recorded path inside that directory, then shorter suffixes. Add an optional `builds.json` in the symbol store to map build IDs to build names. The page displays addresses and build IDs when local files are unavailable. The debugger command uses the loaded module path. Edit it to point to the matching local binary.

The page shows an optional guess only when the explanation provider returns one. It keeps that guess in a separate panel.
