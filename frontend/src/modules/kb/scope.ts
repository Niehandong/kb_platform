// 密钥范围里「知识库」一类的可选项：当前登录账号能访问的知识库
import { http, Kb } from "../../api";

export async function kbScopeOptions(): Promise<{ id: string; name: string }[]> {
  return (await http.get<Kb[]>("/knowledge-bases")).data.map((kb) => ({ id: kb.id, name: kb.name }));
}
