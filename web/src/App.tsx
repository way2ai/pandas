import Header from "./common/Header";
import Footer from "./common/Footer";
import VirtualListPage from "./memo/VirtualListPage";
import Login from "./login/Login";
import "./App.css";
import { useAuthStore } from "./store/AuthStore";

function App() {
  const user = useAuthStore((s) => s.user);
  return (
    <div>
      <Header />
      <div className="hero">{user ? <VirtualListPage /> : <Login />}</div>
      <Footer />
    </div>
  );
}

export default App;
