import re
from django_hosts import patterns, host

host_patterns = patterns(
    "",
    host(
        re.sub(r"_", r"-", r"arches_synthetic_data"),
        "arches_synthetic_data.urls",
        name="arches_synthetic_data",
    ),
)
