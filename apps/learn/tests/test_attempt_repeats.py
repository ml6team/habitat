"""Design note 138, amended 25 Oct 2026 (6, 8), B138.31: an attempt addresses a failure pattern
no earlier attempt of its layer addressed, while one remains. Loop 2's second playbook attempt
named its first attempt's pattern again, though the plan's hypothesis named another; loop 3's
three harness attempts addressed one path cluster in three wordings."""

from habitat_core.learning import RoutedCluster
from habitat_core.weakness import Cluster, Signature, Surface

from habitat_learn.core.attempts import repeated, tried_patterns


def cluster(
    behaviour: str, mechanism: str, *episodes: str, surface: Surface = "context"
) -> RoutedCluster:
    signature = Signature(check="DB", behaviour=behaviour, mechanism=mechanism)  # type: ignore[arg-type]
    return RoutedCluster(
        cluster=Cluster(signature=signature, episodes=episodes, tasks=("7",)), surface=surface
    )


EXCHANGE = cluster("wrong_write", "exchange_delivered_order_items", "e1", "e2")
ADDRESS = cluster("wrong_write", "modify_user_address", "e3")
CLUSTERS = (EXCHANGE, ADDRESS)
EARLIER = (
    f"loop 2, prompt attempt 1 (playbook): pattern: {EXCHANGE.cluster.id}; aim: verify the "
    "order first; no gain, gain +3 pts (95% interval -14 to +19 pts)",
    "loop 2, prompt attempt 2 (resolve): aim: none recorded; not played (refused: the analysis)",
)

# Loop 3's diagnosis, as routed: two path clusters to harness code, the rest to context.
RETURNS = cluster(
    "missing_write", "/agent/orders/#W5490111/return_items", "s1", surface="harness_code"
)
EXCHANGES = cluster(
    "missing_write", "/agent/orders/#W3916020/exchange_items", "s9", surface="harness_code"
)
CANCEL = cluster("wrong_write", "cancel_pending_order", "s2", "s4")
RETURN_WRITE = cluster("wrong_write", "return_delivered_order_items", "s5")
LOOP3 = (CANCEL, RETURN_WRITE, RETURNS, EXCHANGES)
LOOP3_EARLIER = (
    "loop 3, harness attempt 1 (code): pattern: DB/missing_write for return_items tool "
    "execution; aim: Fix harness code for return_items tool execution to ensure correct item "
    "ID mapping; nothing proposed (refused: the coding agent submitted nothing in 8 of 8 turns)",
)


def test_the_patterns_earlier_attempts_of_the_layer_addressed() -> None:
    assert tried_patterns(EARLIER, "prompt") == ((EXCHANGE.cluster.id, "verify the order first"),)
    assert tried_patterns(EARLIER, "harness") == ()


def test_a_pattern_an_earlier_attempt_addressed_repeats_while_another_remains() -> None:
    tried = tried_patterns(EARLIER, "prompt")
    why = repeated(EXCHANGE.cluster.id, "", "prompt", tried, CLUSTERS)
    assert why is not None
    assert "an earlier prompt attempt already addressed" in why
    assert ADDRESS.cluster.id in why
    named = "the agent writes wrong items with exchange_delivered_order_items"
    assert repeated(named, "", "prompt", tried, CLUSTERS) is not None
    assert repeated(ADDRESS.cluster.id, "", "prompt", tried, CLUSTERS) is None


def test_once_every_cluster_was_addressed_a_repeat_is_allowed() -> None:
    tried = ((EXCHANGE.cluster.id, ""), (ADDRESS.cluster.id, ""))
    assert repeated(EXCHANGE.cluster.id, "", "prompt", tried, CLUSTERS) is None


def test_a_pattern_in_words_repeats_only_its_own_words() -> None:
    tried = (("the agent never asks for the order id", ""),)
    assert repeated("The agent never asks for the order id.", "", "prompt", tried, CLUSTERS)
    assert repeated("the agent skips the confirmation", "", "prompt", tried, CLUSTERS) is None


def test_a_path_cluster_is_named_by_its_field_in_the_pattern_or_the_aim() -> None:
    tried = tried_patterns(LOOP3_EARLIER, "harness")
    aim = "Fix harness code for return_items tool execution to persist the return"
    assert repeated("DB/missing_write", aim, "harness", tried, LOOP3) is not None
    assert repeated(RETURNS.cluster.id, aim, "harness", tried, LOOP3) is not None
    exchange = "Fix harness code so exchange_items are written"
    assert repeated("DB/missing_write", exchange, "harness", tried, LOOP3) is None


def test_a_field_is_a_whole_word() -> None:
    tried = tried_patterns(LOOP3_EARLIER, "harness")
    aim = "verify the order before return_delivered_order_items"
    assert repeated("a wrong return write", aim, "harness", tried, LOOP3) is None


def test_asked_again_the_layers_own_clusters_come_first() -> None:
    tried = tried_patterns(LOOP3_EARLIER, "harness")
    why = repeated(RETURNS.cluster.id, "", "harness", tried, LOOP3)
    assert why is not None
    assert why.index(EXCHANGES.cluster.id) < why.index(CANCEL.cluster.id)
