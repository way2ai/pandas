import { http } from "@/services/request";
import { useEffect, useState } from "react";

interface Item {
  id: number;
  name: string;
}

interface AgentResult {
  list: Item[];
}

export default function AgentPage() {
  const [agents, setAgents] = useState<Item[]>([]);

  useEffect(() => {
    const fetchAgentList = async () => {
      const data = await http.get<AgentResult>("/agent/list");
      setAgents(data.list);
    };
    fetchAgentList();
  }, []);

  return (
    <div>
      <h3>Agent Page</h3>
      <ul>
        {agents.map((agent) => (
          <li key={agent.id}>
            {agent.id}-{agent.name}
          </li>
        ))}
      </ul>
    </div>
  );
}
