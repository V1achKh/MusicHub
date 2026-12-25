"""Pure local parsers + conservative, indexed matching; never contact a provider."""
from .parse import parse, normalized, key_for, semhash
from .match import Index, match
