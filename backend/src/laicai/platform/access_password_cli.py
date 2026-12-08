"""Interactive-only password verifier generation; never accept a password in argv."""

import getpass
import sys
import warnings


def main(argv=None) -> int:
    try:
        arguments = sys.argv[1:] if argv is None else argv
        if arguments or not sys.stdin.isatty() or not sys.stderr.isatty():
            raise ValueError
        # If hidden input is unavailable, do not permit getpass's echoing fallback.
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            first = getpass.getpass("Password (14-256 UTF-8 bytes): ", stream=sys.stderr)
            second = getpass.getpass("Confirm password: ", stream=sys.stderr)
        if first != second:
            raise ValueError
        from laicai.platform.access_password import hash_password

        verifier = hash_password(first)
        sys.stdout.write(verifier + "\n")
        return 0
    except (Exception, KeyboardInterrupt):
        sys.stderr.write("ACCESS_PASSWORD_GENERATION_FAILED\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
