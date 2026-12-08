import { useContext } from 'react';
import { LogOut, ShieldCheck } from 'lucide-react';
import { Button } from '../components/ui/button';
import { AccessContext } from './access-context';
import { AccessRegistrationNotice } from './AccessRegistrationNotice';

export function AccessSessionControl() {
  const access = useContext(AccessContext);
  if (!access) return null;
  return (
    <section className="access-session-control" aria-label="访问会话">
      <div>
        <ShieldCheck size={18} />
        <strong>单用户访问已验证</strong>
      </div>
      <p>退出会清除本页的私有显示。已提交操作不会撤回，请先保存编辑并核对处理结果。</p>
      <AccessRegistrationNotice registration={access.registration} compact />
      <Button variant="outline" onClick={access.logout}>
        <LogOut size={15} />
        退出访问
      </Button>
    </section>
  );
}
