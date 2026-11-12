import { BrowserRouter as Router, Routes, Route } from "react-router-dom";
import Layout from "./components/Layout";
import Dashboard from "./pages/Dashboard";
import People from "./pages/People";
import Transactions from "./pages/Transactions";
import PropertiesAndGarages from "./pages/PropertiesAndGarage";
import Sales from "./pages/Sales";
import IncomeReport from "./pages/IncomeReport";
import ExportPage from "./pages/Export";
import Settings from "./pages/Settings";
import ContractsTable from "./pages/Contracts";
import AllContracts from "./pages/AllContracts";
import Sysadmin from "./pages/Sysadmin";
import Conciliar from "./pages/Conciliar";
import AuthProvider from "../context/AuthProvider";
import Login from "./pages/Login";
import PrivateRoute from "../routes/PrivateRoute";
import AdminRoute from "../routes/AdminRoute";
import './App.css';




function App() {
  return (
    <AuthProvider>
      <Router>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route
            path="/"
            element={
              <PrivateRoute>
                <Layout>
                  <Dashboard />
                </Layout>
              </PrivateRoute>
            }
          />
          <Route
            path="/people"
            element={
              <PrivateRoute>
                <Layout>
                  <People />
                </Layout>
              </PrivateRoute>
            }
          />
          <Route
            path="/properties"
            element={
              <PrivateRoute>
                <Layout>
                  <PropertiesAndGarages />
                </Layout>
              </PrivateRoute>
            }
          />
          <Route
            path="/sales"
            element={
              <PrivateRoute>
                <Layout>
                  <Sales />
                </Layout>
              </PrivateRoute>
            }
          />
          <Route
            path="/ingresos"
            element={
              <PrivateRoute>
                <Layout>
                  <IncomeReport />
                </Layout>
              </PrivateRoute>
            }
          />
          <Route
            path="/exportar"
            element={
              <PrivateRoute>
                <Layout>
                  <ExportPage />
                </Layout>
              </PrivateRoute>
            }
          />
          <Route
            path="/configuracion"
            element={
              <PrivateRoute>
                <Layout>
                  <Settings />
                </Layout>
              </PrivateRoute>
            }
          />
          <Route
            path="/transactions"
            element={
              <PrivateRoute>
                <Layout>
                  <Transactions />
                </Layout>
              </PrivateRoute>
            }
          />
          <Route
            path="/conciliar"
            element={
              <PrivateRoute>
                <Layout>
                  <Conciliar />
                </Layout>
              </PrivateRoute>
            }
          />
          <Route
            path="/contracts"
            element={
              <PrivateRoute>
                <Layout>
                  <ContractsTable />
                </Layout>
              </PrivateRoute>
            }
          />
          <Route
            path="/all-contracts"
            element={
              <PrivateRoute>
                <Layout>
                  <AllContracts />
                </Layout>
              </PrivateRoute>
            }
          />
          <Route
            path="/sysadmin"
            element={
              <AdminRoute>
                <Layout>
                  <Sysadmin />
                </Layout>
              </AdminRoute>
            }
          />
        </Routes>
      </Router>
    </AuthProvider>
  );
}

export default App;
