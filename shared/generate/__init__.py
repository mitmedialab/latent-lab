"""Generate — agentic dataset collection (ADR-073).

Public surface: the collector registry (specs importable by both
servers; implementations live only in the generate-worker image), plan
validation, and conversation/credential helpers. Importing this package
registers the generate_* job-kind handlers as a side effect (the
shared/ingest convention); workers still only RUN them when their claim
loop asks for those kinds — the generate-worker passes GENERATE_KINDS
explicitly, and the processing-server worker never registers them.
"""

from .collectors import (  # noqa: F401
    CapReached,
    CollectorSpec,
    all_collector_specs,
    build_collector,
    get_collector_spec,
    register_collector,
)
from .plan import (  # noqa: F401
    PlanValidationError,
    deployment_caps,
    validate_plan,
)
from .service import (  # noqa: F401
    append_message,
    chat_history_for_agent,
    create_conversation,
    credential_ids_for_conversation,
    decrypt_credential,
    delete_conversation,
    get_conversation_for_owner,
    get_messages,
    list_conversations,
    store_credential,
)
from .steps import GENERATE_KINDS, item_to_delivery  # noqa: F401  (registers @step handlers)
