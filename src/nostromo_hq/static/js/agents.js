  function renderAgents(agentsPayload) {
    if (!agentsPayload || !Array.isArray(agentsPayload.agents)) {
      return;
    }
    state.latestAgents = agentsPayload;
    for (const agent of agentsPayload.agents) {
      renderAgentView(agent);
    }
    if (typeof syncAgentElapsedTicker === "function") {
      syncAgentElapsedTicker();
    }
  }
