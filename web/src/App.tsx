import Header from "./common/Header";
import Footer from "./common/Footer";
import VirtualListPage from "./memo/VirtualListPage";
import Login from "./login/Login";
import "./App.css";

function App() {
  return (
    <>
      <Header />
      <div className="hero">
        <Login />
      </div>
      <Footer />
    </>
  );
}

export default App;
