from typing import Final

from standards_testkit.snapshots import PolicyCases

from standards_rust.languages.rust import STANDARD_POLICY

policy_run: Final = PolicyCases(standard=STANDARD_POLICY)
