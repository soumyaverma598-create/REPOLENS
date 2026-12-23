"use client";

import { useMemo, useState } from "react";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Graph, SourceFile } from "@/lib/api";

interface TreeNode {
  name: string;
  path: string;
  files: SourceFile[];
  folders: TreeNode[];
}

interface GraphNodeData extends Record<string, unknown> {
  label: string;
  kind: "root" | "folder" | "file" | "module";
  filePath?: string;
  count?: number;
  collapsed?: boolean;
  onActivate?: () => void;
}

type RepoNode = Node<GraphNodeData, "repository">;

function makeTree(files: SourceFile[]): TreeNode {
  const root: TreeNode = { name: "", path: "", files: [], folders: [] };
  for (const file of files) {
    const parts = file.path.split("/");
    parts.pop();
    let current = root;
    for (const part of parts) {
      let folder = current.folders.find((item) => item.name === part);
      if (!folder) {
        folder = {
          name: part,
          path: current.path ? `${current.path}/${part}` : part,
          files: [],
          folders: [],
        };
        current.folders.push(folder);
      }
      current = folder;
    }
    current.files.push(file);
  }
  return root;
}

function descendants(node: TreeNode): SourceFile[] {
  return [...node.files, ...node.folders.flatMap(descendants)];
}

function displayName(path: string): string {
  return path.split("/").at(-1) ?? path;
}

function RepositoryNode({ data }: NodeProps<RepoNode>) {
  const label = data.kind === "root" ? "Repository" : data.label;
  return (
    <div
      className={`graph-node graph-node-${data.kind}`}
      onClick={data.onActivate}
      role={data.onActivate ? "button" : undefined}
      tabIndex={data.onActivate ? 0 : undefined}
      title={data.kind === "folder" ? `${data.label} (${data.count} files)` : data.label}
      onKeyDown={(event) => {
        if (data.onActivate && (event.key === "Enter" || event.key === " ")) {
          event.preventDefault();
          data.onActivate();
        }
      }}
    >
      <Handle className="graph-handle" position={Position.Top} type="target" />
      <span className="graph-dot" />
      <span className="graph-node-label">{label}</span>
      {data.kind === "folder" && data.collapsed && (
        <span className="graph-node-count">{data.count}</span>
      )}
      <Handle className="graph-handle" position={Position.Bottom} type="source" />
    </div>
  );
}

const nodeTypes = { repository: RepositoryNode };

function radialPoint(centerX: number, centerY: number, radius: number, angle: number) {
  return { x: centerX + Math.cos(angle) * radius, y: centerY + Math.sin(angle) * radius };
}

export default function GraphView({
  files,
  graph,
  mode,
  onModeChange,
  repositoryName,
  onSelectFile,
}: {
  files: SourceFile[];
  graph: Graph;
  mode: "files" | "modules";
  onModeChange: (mode: "files" | "modules") => void;
  repositoryName: string;
  onSelectFile: (path: string) => void;
}) {
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const tree = useMemo(() => makeTree(files), [files]);

  const { nodes, edges } = useMemo(() => {
    const centerX = 280;
    const centerY = 180;
    const flowNodes: RepoNode[] = [];
    const flowEdges: Edge[] = [];
    const edgeOptions = {
      type: "default",
      style: { stroke: "#414951", strokeWidth: 1 },
      interactionWidth: 12,
    };

    if (mode === "modules") {
      const count = Math.max(graph.nodes.length, 1);
      flowNodes.push({
        id: "module-root",
        type: "repository",
        position: { x: centerX - 3, y: centerY - 3 },
        data: { label: repositoryName, kind: "root" },
        draggable: false,
        selectable: false,
      });
      graph.nodes.forEach((item, index) => {
        const angle = (index / count) * Math.PI * 2 - Math.PI / 2;
        const point = radialPoint(centerX, centerY, 150, angle);
        flowNodes.push({
          id: item.id,
          type: "repository",
          position: { x: point.x - 4, y: point.y - 4 },
          data: { label: item.id, kind: "module", filePath: item.id, onActivate: () => onSelectFile(item.id) },
          draggable: false,
        });
      });
      const cycleFiles = new Set(graph.circular_dependencies.flat());
      graph.edges.forEach((edge) => {
        flowEdges.push({
          id: `${edge.source}->${edge.target}`,
          source: edge.source,
          target: edge.target,
          markerEnd: { type: MarkerType.ArrowClosed, color: "#68737f" },
          ...edgeOptions,
          style: {
            ...edgeOptions.style,
            stroke: cycleFiles.has(edge.source) && cycleFiles.has(edge.target) ? "#9a7bdf" : "#586471",
          },
        });
      });
    } else {
      flowNodes.push({
        id: "file-root",
        type: "repository",
        position: { x: centerX - 7, y: centerY - 7 },
        data: { label: repositoryName, kind: "root" },
        draggable: false,
        selectable: false,
      });
      const addTree = (
        node: TreeNode,
        depth: number,
        start: number,
        end: number,
        parentId: string,
      ) => {
        const children = [
          ...[...node.folders].sort((a, b) => a.name.localeCompare(b.name)),
          ...[...node.files].sort((a, b) => a.path.localeCompare(b.path)),
        ];
        let cursor = start;
        for (const child of children) {
          const isFolder = "folders" in child;
          const fileList = isFolder ? descendants(child) : [child as SourceFile];
          const span = (end - start) * (fileList.length / Math.max(files.length, 1));
          const childStart = cursor;
          const childEnd = childStart + span;
          cursor = childEnd;
          const angle = (childStart + childEnd) / 2;
          const id = isFolder ? `folder:${child.path}` : `file:${child.path}`;
          if (isFolder) {
            const isCollapsed = collapsed.has(child.path);
            const point = radialPoint(centerX, centerY, Math.min(depth * 85, 195), angle);
            flowNodes.push({
              id,
              type: "repository",
              position: { x: point.x - 5, y: point.y - 5 },
              data: {
                label: child.name,
                kind: "folder",
                count: fileList.length,
                collapsed: isCollapsed,
                onActivate: () => {
                  setCollapsed((current) => {
                    const next = new Set(current);
                    if (next.has(child.path)) next.delete(child.path);
                    else next.add(child.path);
                    return next;
                  });
                },
              },
              draggable: false,
            });
            flowEdges.push({ id: `${parentId}->${id}`, source: parentId, target: id, ...edgeOptions });
            if (!isCollapsed) addTree(child, depth + 1, childStart, childEnd, id);
          } else {
            const point = radialPoint(centerX, centerY, 255, angle);
            flowNodes.push({
              id,
              type: "repository",
              position: { x: point.x - 4, y: point.y - 4 },
              data: {
                label: child.path,
                kind: "file",
                filePath: child.path,
                onActivate: () => onSelectFile(child.path),
              },
              draggable: false,
            });
            flowEdges.push({ id: `${parentId}->${id}`, source: parentId, target: id, ...edgeOptions });
          }
        }
      };
      addTree(tree, 1, -Math.PI / 2, (Math.PI * 3) / 2, "file-root");
    }
    return { nodes: flowNodes, edges: flowEdges };
  }, [collapsed, files, graph, mode, onSelectFile, repositoryName, tree]);

  return (
    <div className="repository-graph">
      <div className="graph-mode-toggle" aria-label="Graph mode">
        <button
          aria-pressed={mode === "files"}
          className={mode === "files" ? "is-active" : ""}
          onClick={() => onModeChange("files")}
          type="button"
        >
          Files
        </button>
        <button
          aria-pressed={mode === "modules"}
          className={mode === "modules" ? "is-active" : ""}
          onClick={() => onModeChange("modules")}
          type="button"
        >
          Modules
        </button>
      </div>
      {mode === "files" && (
        <p className="graph-help">Select a file · select a folder to collapse</p>
      )}
      {files.length ? (
        <ReactFlow
          aria-label={mode === "files" ? "Repository file graph" : "Module dependency graph"}
          edges={edges}
          fitView
          fitViewOptions={{ padding: 0.2, minZoom: 0.35, maxZoom: 1.2 }}
          minZoom={0.2}
          maxZoom={2}
          nodes={nodes}
          nodeTypes={nodeTypes}
          nodesConnectable={false}
          nodesDraggable={false}
          proOptions={{ hideAttribution: true }}
          zoomOnDoubleClick={false}
        >
          <Background color="#292f37" gap={20} size={1} />
          <Controls showInteractive={false} />
        </ReactFlow>
      ) : (
        <div className="graph-empty">Analyze a repository to explore its files.</div>
      )}
    </div>
  );
}
