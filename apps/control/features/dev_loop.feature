Feature: `habitat dev` plays the dev panel per option, in a run of its own, against a clock
  The bake-off and the ten-minute dev target: the fixed train panel once per model option,
  every episode in the backends' slots, a report per arm, and an exit code that says whether
  the panel fit its budget. Design note 124 §4.

  Background:
    Given the reference workspace with fake services on the "local" profile

  Scenario: B124.4 An option the profile does not declare is refused before anything plays
    When a dev check runs with the option "gpt-9"
    Then it is refused naming "gpt-9"
    And no session was opened

  Scenario: B124.8 A dev check plays the panel once per option, in a run of its own
    When a dev check runs with the options "qwen2b-none" and "e4b-low"
    Then 18 episodes ran in a run whose name starts with "dev-local-"
    And every episode of arm "e4b-low" ran the agent on that option
    And no episode was recorded in the workspace's run
    And the report has a row for "qwen2b-none" and "e4b-low" and says "dev check, not a result"

  Scenario: B124.8 Without options the panel plays once on the profile's routes
    When a dev check runs with no option
    Then 9 episodes ran in a run whose name starts with "dev-local-"
    And the report has a row for "local"

  Scenario: B124.9 Within the budget the check exits 0, over it 3
    Given a clock on which the dev check takes 9 minutes
    When the dev check runs from the command line
    Then it exits 0 saying "within the budget"
    Given a clock on which the dev check takes 12 minutes
    When the dev check runs from the command line
    Then it exits 3 saying "over the budget by 2 minutes"

  Scenario: B124.5 serve-plan prints the server settings a profile needs
    When "habitat serve-plan --profile local_fast --env" runs
    Then it prints "OLLAMA_NUM_PARALLEL=2" and "OLLAMA_MAX_LOADED_MODELS=2"
    When "habitat serve-plan --profile local_smoke --env" runs
    Then it prints "OLLAMA_NUM_PARALLEL=3" and "OLLAMA_MAX_LOADED_MODELS=1"

  Scenario: B124.13 serve-plan prints one llama-server command per workstation backend
    When "habitat serve-plan --profile workstation --llama" runs
    Then it prints a llama-server command for each of "llama_agent", "llama_customer", "llama_q2b", "llama_q4b", "llama_q9b" and "llama_q122b"
    And the command for "llama_agent" loads "unsloth/Qwen3.5-35B-A3B-GGUF:Q4_K_M" as "qwen3.5-35b-a3b" on port 8081 with 9 slots

  # llama-server asks for no key, so it listens on this machine only, as the vLLM servers do.
  Scenario: B124.13 A llama-server listens on this machine only unless LLAMA_HOST names an address
    When "habitat serve-plan --profile workstation --llama" runs
    Then every llama-server command listens on "127.0.0.1" when LLAMA_HOST is unset
    And every llama-server command listens on "172.17.0.1" when LLAMA_HOST is "172.17.0.1"

  # Design note 156, D12 (8 Dec 2026): a route's `reasoning_effort: none` reaches llama.cpp,
  # which ignores it; the server's chat template must be told, as the vLLM servers are.
  Scenario: D12 A llama-server whose routes all run without reasoning starts with thinking off
    When "habitat serve-plan --profile workstation_9b --llama" runs
    Then the command for "llama_q9b" starts with thinking off

  # Design note 124, amendment §3: the vLLM servers' commands, the tunnel and servers per
  # experiment.

  Scenario: B124.16 serve-plan prints a docker run line per vLLM server, sized by the whole profile's plan
    When "habitat serve-plan --profile workstation_fast --commands" runs
    Then it prints a docker run command for each of "ws_e2b", "ws_e4b", "ws_q2b" and "ws_q4b"
    And the command for "ws_q4b" serves "Qwen/Qwen3.5-4B" as "qwen3.5:4b-16k" on "127.0.0.1:8191:8000" with the "qwen3_coder" and "qwen3" parsers
    And every command pins "vllm/vllm-openai:v0.32.0", caches prefixes, reports cached tokens and takes its sequences, window and memory share from the plan
    And no command turns thinking off, since every server carries a "-low" option

  Scenario: B124.24 serve-plan for an experiment prints only the servers its arms and members call
    Given the experiment "cf-ws": cfrontier-dev on the "workstation_fast" profile
    When "habitat serve-plan --experiment cf-ws --commands" runs
    Then it prints a docker run command for each of "ws_e4b", "ws_q2b" and "ws_q4b"
    And the command for "ws_e4b" has 161 sequences: four arms' customers, the "e4b-low" agent and a spare

  Scenario: B124.24 An experiment on another profile than the one asked for is refused naming both
    Given the experiment "cf-ws": cfrontier-dev on the "workstation_fast" profile
    When "habitat serve-plan --profile local_fast --experiment cf-ws --commands" is refused
    Then it says "workstation_fast" and "local_fast"

  Scenario: B124.17 serve-plan prints one ssh tunnel for every server port the profile reaches
    When "habitat serve-plan --profile workstation_fast --tunnel ws.example" runs
    Then it prints the line "ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 8191:127.0.0.1:8191 -L 8192:127.0.0.1:8192 -L 8193:127.0.0.1:8193 -L 8194:127.0.0.1:8194 ws.example"

  Scenario: B124.24 The bring-up removes the running servers, then starts each after the previous one answers
    Given the experiment "cf-ws": cfrontier-dev on the "workstation_fast" profile
    When "habitat serve-plan --experiment cf-ws --script" runs
    And the script runs against a stand-in docker whose servers answer on their second probe
    Then it removed the running "habitat-ws-" containers before starting any
    And it started "habitat-ws-e4b", "habitat-ws-q2b" and "habitat-ws-q4b" in that order, each after the previous one answered

  Scenario: B124.26 The bring-up keeps the servers' files in the workstation directory it is given
    Given the experiment "cf-ws": cfrontier-dev on the "workstation_fast" profile
    When "habitat serve-plan --experiment cf-ws --script" runs
    And the script runs against a stand-in docker with the workstation directory "lab/habitat"
    Then every server mounts "lab/habitat/huggingface" as its model cache, made before it started

  Scenario: B124.26 Without a directory the bring-up uses habitat in the workstation user's home
    Given the experiment "cf-ws": cfrontier-dev on the "workstation_fast" profile
    When "habitat serve-plan --experiment cf-ws --script" runs
    And the script runs against a stand-in docker whose servers answer on their second probe
    Then every server mounts "home/habitat/huggingface" as its model cache, made before it started

  Scenario: B130.15 A learner round plays as many batch episodes at once as the agent's backends allow
    Then a round for "gus" on "workstation_fast" may play 32 episodes at once
    And a round for "gus" on "local_fast" plays one episode at a time
