// 认证模块在操作日志中的中文名
import { ModuleLabels } from "../labels";

const labels: ModuleLabels = {
  actions: {
    "account.create": "创建账号",
    "account.update": "修改账号",
    "account.reset_password": "重置密码",
    "account.import": "批量导入账号",
    "auth.change_password": "修改密码",
    "key.create": "创建密钥",
    "key.update": "修改密钥",
    "key.revoke": "删除密钥",
    "key.delete": "删除密钥",
    "key.reveal": "复制密钥",
    "group.create": "创建分组",
    "group.update": "修改分组",
    "group.delete": "删除分组",
    "group.member_add": "添加分组成员",
    "group.member_remove": "移除分组成员",
  },
  actionGroups: [
    { value: "account", label: "账号" },
    { value: "group", label: "分组" },
    { value: "key", label: "密钥" },
  ],
  details: {
    username: "登录名",
    owner: "所属账号",
    subject: "对象",
    subject_type: "对象类型",
    level: "权限",
    account_type: "账号类型",
    is_admin: "管理员",
    capabilities: "能力",
    scope: "限定范围",
    kb_count: "限定知识库数",
    rate_limit: "每分钟上限",
    expires_at: "过期时间",
  },
};
export default labels;
