import Footer from "@/components/layout/Footer";
import Header from "@/components/layout/Header";
import AgentPage from "@/components/pages/agent/AgentPage";
import Home from "@/components/pages/home/HomePage";
import Login from "@/components/pages/login/LoginPage";
import VirtualListPage from "@/demo/memo/VirtualListPageDemo";
import { Navigate, Route, Routes, useLocation } from "react-router";
import "./App.css";
import WorkflowEditorPage from "./components/pages/workflow/WorkflowEditorPage";
import WorkflowListPage from "./components/pages/workflow/WorkflowListPage";
import { useAuthStore } from "./stores/authStore";

interface RequireAuthProps {
  children: React.ReactNode;
}

function RequireAuth({ children }: RequireAuthProps) {
  const user = useAuthStore((s) => s.user);
  if (!user) return <Navigate to="/signin" replace />;
  return <>{children}</>;
}

function RedirectIfAuth({ children }: RequireAuthProps) {
  const user = useAuthStore((s) => s.user);
  if (user) return <Navigate to="/" replace />;
  return <>{children}</>;
}

function App() {
  const location = useLocation();
  // 工作流详情工作台（/workflows/:id/...）采用全屏高度布局，不渲染底部 Footer；
  // 独立 Web 对话入口（/workflows/:id/web）进一步隐藏顶栏 Header，呈现纯净 Dify 风格聊天页。
  const isWorkflowStudio = /^\/workflows\/[^/]+/.test(location.pathname);
  const isWorkflowWebApp = /^\/workflows\/[^/]+\/web$/.test(location.pathname);

  return (
    <div className={isWorkflowStudio ? "app-layout app-layout--fullscreen" : "app-layout"}>
      {!isWorkflowWebApp && <Header />}
      <main className="app-main">
        <Routes>
          <Route
            path="/signin"
            element={
              <RedirectIfAuth>
                <Login mode="signin" />
              </RedirectIfAuth>
            }
          />
          <Route
            path="/signup"
            element={
              <RedirectIfAuth>
                <Login mode="signup" />
              </RedirectIfAuth>
            }
          />
          <Route
            path="/VirtualList"
            element={
              <RequireAuth>
                <VirtualListPage />
              </RequireAuth>
            }
          />
          <Route
            path="/agent"
            element={
              <RequireAuth>
                <AgentPage />
              </RequireAuth>
            }
          />
          <Route
            path="/workflows"
            element={
              <RequireAuth>
                <WorkflowListPage />
              </RequireAuth>
            }
          />
          {/* 参考 Dify 路径式路由：/workflows/:id/workflow | access | logs | monitoring | web */}
          <Route
            path="/workflows/:id"
            element={
              <RequireAuth>
                <Navigate to="workflow" replace />
              </RequireAuth>
            }
          />
          <Route
            path="/workflows/:id/runs"
            element={
              <RequireAuth>
                <Navigate to="../logs" replace />
              </RequireAuth>
            }
          />
          <Route
            path="/workflows/:id/:section"
            element={
              <RequireAuth>
                <WorkflowEditorPage />
              </RequireAuth>
            }
          />
          <Route path="/" element={<Home />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
      {!isWorkflowStudio && <Footer />}
    </div>
  );
}

export default App;
