import { createContext, type ComponentChildren } from "preact";
import { useContext } from "preact/hooks";

const ProjectContext = createContext({ id: "", name: "" });

export function ProjectProvider({
  id,
  name,
  children,
}: {
  id: string;
  name: string;
  children: ComponentChildren;
}) {
  return <ProjectContext.Provider value={{ id, name }}>{children}</ProjectContext.Provider>;
}

export function useProject(): { id: string; name: string } {
  return useContext(ProjectContext);
}
