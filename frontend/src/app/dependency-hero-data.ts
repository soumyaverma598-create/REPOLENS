export type HeroNodeKind = "endpoint" | "service" | "function" | "repository" | "database";

export interface HeroGraphNode {
  id: string;
  moduleId: string;
  kind: HeroNodeKind;
  label: string;
  x: number;
  y: number;
  delay: number;
  pulseDelay?: number;
}

export interface HeroGraphModule {
  id: string;
  label: string;
  x: number;
  y: number;
  width: number;
  height: number;
  delay: number;
}

export interface HeroGraphEdge {
  id: string;
  moduleId: string;
  source: string;
  target: string;
  path: string;
  delay: number;
}

export interface HeroGraphPulse {
  id: string;
  path: string;
  delay: number;
}

const MODULES = [
  {
    id: "auth",
    label: "auth",
    endpoints: ["POST /login", "GET /me"],
    service: "auth_service",
    functions: ["validate", "token", "authorize"],
    repositories: ["user_repo", "session_repo"],
    models: ["User", "Session"],
  },
  {
    id: "orders",
    label: "orders",
    endpoints: ["GET /orders", "POST /orders"],
    service: "order_service",
    functions: ["list_orders", "create_order", "price_order"],
    repositories: ["order_repo", "line_repo"],
    models: ["Order", "LineItem"],
  },
  {
    id: "billing",
    label: "billing",
    endpoints: ["POST /charge", "GET /invoice"],
    service: "billing_service",
    functions: ["charge", "invoice", "authorize_pay"],
    repositories: ["invoice_repo", "payment_repo"],
    models: ["Invoice", "Payment"],
  },
] as const;

const desktopCenters = [72, 205, 345, 490, 635];
const desktopModules: HeroGraphModule[] = [];
const desktopNodes: HeroGraphNode[] = [];
const desktopEdges: HeroGraphEdge[] = [];
const desktopPulses: HeroGraphPulse[] = [];

function edgePath(source: HeroGraphNode, target: HeroGraphNode): string {
  const control = Math.max(12, (target.x - source.x) * 0.36);
  return `M${source.x} ${source.y} C${source.x + control} ${source.y} ${target.x - control} ${target.y} ${target.x} ${target.y}`;
}

function routePath(nodes: HeroGraphNode[]): string {
  if (nodes.length === 0) return "";
  return `M${nodes[0].x} ${nodes[0].y} ${nodes.slice(1).map((target, index) => {
    const source = nodes[index];
    const control = Math.max(12, (target.x - source.x) * 0.36);
    return `C${source.x + control} ${source.y} ${target.x - control} ${target.y} ${target.x} ${target.y}`;
  }).join(" ")}`;
}

function addEdge(
  moduleId: string,
  sourceId: string,
  targetId: string,
  delay: number,
): void {
  const source = desktopNodes.find((node) => node.id === sourceId);
  const target = desktopNodes.find((node) => node.id === targetId);
  if (!source || !target) return;
  desktopEdges.push({
    id: `${sourceId}-${targetId}`,
    moduleId,
    source: sourceId,
    target: targetId,
    path: edgePath(source, target),
    delay,
  });
}

MODULES.forEach((module, moduleIndex) => {
  const top = 42 + moduleIndex * 146;
  const prefix = module.id;
  const moduleDelay = moduleIndex * 0.28;
  desktopModules.push({
    id: module.id,
    label: module.label,
    x: 5,
    y: top,
    width: 710,
    height: 134,
    delay: moduleIndex * 4,
  });

  const groupNodes: HeroGraphNode[] = [
    ...module.endpoints.map((label, index) => ({
      id: `${prefix}-endpoint-${index}`,
      moduleId: prefix,
      kind: "endpoint" as const,
      label: index === 0 ? label : "",
      x: desktopCenters[0],
      y: top + (index === 0 ? 43 : 107),
      delay: moduleDelay + index * 0.05,
    })),
    {
      id: `${prefix}-service`,
      moduleId: prefix,
      kind: "service" as const,
      label: module.service,
      x: desktopCenters[1],
      y: top + 75,
      delay: moduleDelay + 0.08,
    },
    ...module.functions.map((label, index) => ({
      id: `${prefix}-function-${index}`,
      moduleId: prefix,
      kind: "function" as const,
      label: moduleIndex === 0 && index === 0 ? label : "",
      x: desktopCenters[2],
      y: top + 43 + index * 40,
      delay: moduleDelay + 0.11 + index * 0.04,
    })),
    ...module.repositories.map((label, index) => ({
      id: `${prefix}-repository-${index}`,
      moduleId: prefix,
      kind: "repository" as const,
      label: moduleIndex === 0 && index === 0 ? label : "",
      x: desktopCenters[3],
      y: top + (index === 0 ? 54 : 102),
      delay: moduleDelay + 0.24 + index * 0.04,
    })),
    ...module.models.map((label, index) => ({
      id: `${prefix}-database-${index}`,
      moduleId: prefix,
      kind: "database" as const,
      label: index === 0 ? label : "",
      x: desktopCenters[4],
      y: top + (index === 0 ? 54 : 102),
      delay: moduleDelay + 0.32 + index * 0.04,
    })),
  ];
  desktopNodes.push(...groupNodes);

  const routeIds = [
    `${prefix}-endpoint-0`,
    `${prefix}-service`,
    `${prefix}-function-0`,
    `${prefix}-repository-0`,
    `${prefix}-database-0`,
  ];
  const pulseDelay = moduleIndex * 4;
  routeIds.forEach((id, index) => {
    const node = groupNodes.find((item) => item.id === id);
    if (node) node.pulseDelay = pulseDelay + index * 0.28;
  });
  desktopPulses.push({
    id: `${prefix}-request-pulse`,
    path: routePath(routeIds.map((id) =>
      groupNodes.find((node) => node.id === id),
    ).filter((node): node is HeroGraphNode => node !== undefined)),
    delay: pulseDelay,
  });

  const apiIds = [`${prefix}-endpoint-0`, `${prefix}-endpoint-1`];
  const functionIds = [0, 1, 2].map((index) => `${prefix}-function-${index}`);
  const repositoryIds = [0, 1].map((index) => `${prefix}-repository-${index}`);
  const databaseIds = [0, 1].map((index) => `${prefix}-database-${index}`);
  let edgeDelay = moduleDelay + 0.48;
  apiIds.forEach((id) => addEdge(prefix, id, `${prefix}-service`, edgeDelay += 0.015));
  functionIds.forEach((id) => addEdge(prefix, `${prefix}-service`, id, edgeDelay += 0.015));
  addEdge(prefix, functionIds[0], repositoryIds[0], edgeDelay += 0.015);
  addEdge(prefix, functionIds[0], repositoryIds[1], edgeDelay += 0.015);
  addEdge(prefix, functionIds[1], repositoryIds[0], edgeDelay += 0.015);
  addEdge(prefix, functionIds[1], repositoryIds[1], edgeDelay += 0.015);
  addEdge(prefix, functionIds[2], repositoryIds[1], edgeDelay += 0.015);
  repositoryIds.forEach((repoId) => {
    databaseIds.forEach((databaseId) => {
      addEdge(prefix, repoId, databaseId, edgeDelay += 0.015);
    });
  });
});

const mobileModules: HeroGraphModule[] = [];
const mobileNodes: HeroGraphNode[] = [];
const mobileEdges: HeroGraphEdge[] = [];
const mobilePulses: HeroGraphPulse[] = [];
const mobileCenters = [37, 108, 180, 252, 323];

MODULES.forEach((module, moduleIndex) => {
  const top = 38 + moduleIndex * 124;
  const centerY = top + 59;
  const prefix = module.id;
  mobileModules.push({
    id: prefix,
    label: module.label,
    x: 4,
    y: top,
    width: 352,
    height: 112,
    delay: moduleIndex * 4,
  });
  const mobileLabels = [
    module.endpoints[0],
    module.service.replace("_service", ""),
    moduleIndex === 0 ? module.functions[0] : "",
    moduleIndex === 0 ? module.repositories[0] : "",
    module.models[0],
  ];
  const kinds: HeroNodeKind[] = [
    "endpoint", "service", "function", "repository", "database",
  ];
  const nodes = kinds.map((kind, index): HeroGraphNode => ({
    id: `${prefix}-mobile-${kind}`,
    moduleId: prefix,
    kind,
    label: mobileLabels[index],
    x: mobileCenters[index],
    y: centerY,
    delay: moduleIndex * 0.28 + index * 0.06,
    ...(index < 5
      ? { pulseDelay: moduleIndex * 4 + index * 0.28 }
      : {}),
  }));
  mobileNodes.push(...nodes);
  mobilePulses.push({
    id: `${prefix}-mobile-pulse`,
    path: routePath(nodes),
    delay: moduleIndex * 4,
  });
  for (let index = 0; index < nodes.length - 1; index += 1) {
    mobileEdges.push({
      id: `${prefix}-mobile-edge-${index}`,
      moduleId: prefix,
      source: nodes[index].id,
      target: nodes[index + 1].id,
      path: edgePath(nodes[index], nodes[index + 1]),
      delay: moduleIndex * 0.28 + 0.4 + index * 0.04,
    });
  }
  mobileEdges.push({
    id: `${prefix}-mobile-service-repository`,
    moduleId: prefix,
    source: nodes[1].id,
    target: nodes[3].id,
    path: edgePath(nodes[1], nodes[3]),
    delay: moduleIndex * 0.28 + 0.65,
  });
});

export const desktopHeroGraph = {
  viewBox: "0 0 720 480",
  layerCenters: desktopCenters,
  layers: ["API endpoints", "services", "functions & classes", "repositories", "database"],
  modules: desktopModules,
  nodes: desktopNodes,
  edges: desktopEdges,
  pulses: desktopPulses,
};

export const mobileHeroGraph = {
  viewBox: "0 0 360 420",
  layerCenters: mobileCenters,
  layers: ["API", "service", "function", "repo", "database"],
  modules: mobileModules,
  nodes: mobileNodes,
  edges: mobileEdges,
  pulses: mobilePulses,
};
