import Header from "./common/Header";
import Footer from "./common/Footer";
import VirtualListPage from "./memo/VirtualListPage";
import Login from "./login/Login";
import "./App.css";
import { Route, Routes, Navigate } from "react-router";
import { useAuthStore } from "./store/AuthStore";

function App() {
  const user = useAuthStore((s) => s.user);
  return (
    <div>
      <Header />
      <Routes>
        <Route path="/login" element={<Login />}></Route>
        <Route
          path="/"
          element={user ? <VirtualListPage /> : <Navigate to="/login" replace />}
        ></Route>
      </Routes>
      <Footer />
    </div>
  );
}

export default App;
