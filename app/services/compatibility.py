"""Red-cell transfusion blood group compatibility rules (free of web/DB imports)."""

COMPATIBLE_DONORS: dict[str, tuple[str, ...]] = {
    "O-": ("O-",),
    "O+": ("O-", "O+"),
    "A-": ("O-", "A-"),
    "A+": ("O-", "O+", "A-", "A+"),
    "B-": ("O-", "B-"),
    "B+": ("O-", "O+", "B-", "B+"),
    "AB-": ("O-", "A-", "B-", "AB-"),
    "AB+": ("O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"),
}


def compatible_donor_groups(recipient_group: str) -> tuple[str, ...]:
    """Return all donor blood groups compatible with the recipient's blood group."""
    if recipient_group not in COMPATIBLE_DONORS:
        raise ValueError(f"Unsupported blood group: {recipient_group!r}")
    return COMPATIBLE_DONORS[recipient_group]


def can_donate(donor_group: str, recipient_group: str) -> bool:
    """Return True if `donor_group` red cells can be transfused to `recipient_group`."""
    if donor_group not in COMPATIBLE_DONORS or recipient_group not in COMPATIBLE_DONORS:
        return False
    return donor_group in COMPATIBLE_DONORS[recipient_group]
