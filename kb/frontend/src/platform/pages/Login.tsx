import { LockOutlined, ReadOutlined, UserOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Form, Input } from "antd";
import { useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { Account, errorText, http } from "../../api";
import { useAuth } from "../../auth";

export default function Login() {
  const { account, signIn } = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  if (account) return <Navigate to={account.must_change_password ? "/change-password" : "/kb"} replace />;

  const submit = async (values: { username: string; password: string }) => {
    setBusy(true);
    setError("");
    try {
      const { data } = await http.post<{ token: string; account: Account }>("/auth/login", values);
      signIn(data.token, data.account);
      navigate(data.account.must_change_password ? "/change-password" : "/kb", { replace: true });
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login">
      <div className="login-brand">
        <span className="shell-logo-mark">
          <ReadOutlined />
        </span>
        知识库平台
      </div>
      <p className="login-slogan">把说明书、规格书、常见问题切好、存好、管好，让每个应用都从这里取用</p>
      <Card className="login-card" title="账号密码登录">
        {error && <Alert type="error" message={error} showIcon style={{ marginBottom: 16 }} />}
        <Form onFinish={submit} requiredMark={false} size="large">
          <Form.Item name="username" rules={[{ required: true, message: "请输入登录名" }]}>
            <Input autoFocus autoComplete="username" prefix={<UserOutlined />} placeholder="登录名" />
          </Form.Item>
          <Form.Item name="password" rules={[{ required: true, message: "请输入密码" }]}>
            <Input.Password autoComplete="current-password" prefix={<LockOutlined />} placeholder="密码" />
          </Form.Item>
          <Button type="primary" htmlType="submit" block loading={busy}>
            登录
          </Button>
        </Form>
        <p className="muted" style={{ margin: "16px 0 0", fontSize: 13 }}>
          没有账号或忘记密码，请联系平台管理员。
        </p>
      </Card>
      <div className="login-foot">知识库平台 · 文档入库与检索</div>
    </div>
  );
}
