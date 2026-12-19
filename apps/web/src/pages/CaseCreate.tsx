import { Alert, Button, Card, Col, DatePicker, Form, Input, InputNumber, Modal, Row, Select, Space, Upload } from 'antd';
import type { Dayjs } from 'dayjs';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api, errorMessage } from '../api';
import { categoryLabel, documentTypeLabel } from '../format';
import { useRole } from '../role';

const MATERIALS = {
  travel: [['invoice', '发票'], ['bank_statement', '银行流水'], ['approval_email', '审批邮件']],
  meal: [['invoice', '发票'], ['receipt', '收据']],
  office_supplies: [['invoice', '发票']],
} as const;

type Category = keyof typeof MATERIALS;
interface ExpenseItemValue {
  name?: string;
  amount?: number;
}
interface Reimbursement {
  category: Category;
  amount: number;
  description?: string;
  expense_date?: Dayjs;
  expense_items?: ExpenseItemValue[];
  payee_account?: string;
  payee_bank?: string;
  contact_phone?: string;
}
interface PickedDoc {
  uid: string;
  name: string;
  size: number;
  file: File;
  thumbUrl?: string;
  uploaded: boolean;
  detectedType?: string;
}
interface Draft {
  id: string;
}

type DocKind = 'image' | 'pdf' | 'word' | 'excel' | 'text' | 'other';

/** 后端可解析的扩展名，拖入其它格式时直接提示，避免上传后才报错 */
const SUPPORTED_EXTS = new Set([
  'pdf', 'png', 'jpg', 'jpeg', 'webp', 'bmp', 'tiff', 'txt', 'md', 'csv', 'docx', 'xlsx',
]);

const DOC_BADGES: Record<DocKind, { text: string; className: string }> = {
  image: { text: 'IMG', className: 'doc-badge--image' },
  pdf: { text: 'PDF', className: 'doc-badge--pdf' },
  word: { text: 'DOC', className: 'doc-badge--word' },
  excel: { text: 'XLS', className: 'doc-badge--excel' },
  text: { text: 'TXT', className: 'doc-badge--text' },
  other: { text: 'FILE', className: 'doc-badge--other' },
};

/** 按扩展名判断文件类型，用于卡片图标与预览方式 */
function fileKind(name: string): DocKind {
  const ext = name.split('.').pop()?.toLowerCase() ?? '';
  if (['png', 'jpg', 'jpeg', 'webp', 'bmp', 'tiff', 'gif'].includes(ext)) return 'image';
  if (ext === 'pdf') return 'pdf';
  if (['doc', 'docx'].includes(ext)) return 'word';
  if (['xls', 'xlsx', 'csv'].includes(ext)) return 'excel';
  if (['txt', 'md'].includes(ext)) return 'text';
  return 'other';
}

function formatSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

/** 凭证全屏预览：图片直接展示、PDF 内嵌、纯文本读取内容、其余格式提供下载 */
function DocPreview({ doc }: { doc: PickedDoc }) {
  const [url, setUrl] = useState('');
  const [text, setText] = useState('');
  const kind = fileKind(doc.name);

  // 用 state 承接 objectURL：StrictMode 下 effect 会执行两次，先回收再重建才不会留下失效地址
  useEffect(() => {
    const next = URL.createObjectURL(doc.file);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [doc]);

  useEffect(() => {
    if (kind !== 'text') return;
    let alive = true;
    void doc.file.text().then((content) => {
      if (alive) setText(content.slice(0, 20000));
    });
    return () => {
      alive = false;
    };
  }, [doc, kind]);

  if (kind === 'image') {
    return url ? <img className="doc-preview__image" src={url} alt={doc.name} /> : null;
  }
  if (kind === 'pdf') {
    return <iframe className="doc-preview__frame" src={url} title={doc.name} />;
  }
  if (kind === 'text') {
    return <pre className="doc-preview__text">{text || '正在读取文件内容…'}</pre>;
  }
  const badge = DOC_BADGES[kind];
  return (
    <div className="doc-preview__fallback">
      <span className={`doc-badge ${badge.className}`}>{badge.text}</span>
      <p>该格式暂不支持在线预览</p>
      <a href={url} download={doc.name}>下载文件查看</a>
    </div>
  );
}

export function CaseCreate() {
  const navigate = useNavigate();
  const { userId, user } = useRole();
  const [form] = Form.useForm<Reimbursement>();
  const [docs, setDocs] = useState<PickedDoc[]>([]);
  const [previewDoc, setPreviewDoc] = useState<PickedDoc | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  // 刚点过「添加明细」时不回收空行，避免新行被失焦逻辑立即删除
  const keepEmptyRowRef = useRef(false);
  const expenseItemsRef = useRef<HTMLDivElement>(null);

  // 丢掉完全空白的明细行：留空后又点了别处，就恢复成没有这一行
  const dropEmptyRows = useCallback(() => {
    if (keepEmptyRowRef.current) return;
    const rows = (form.getFieldValue('expense_items') ?? []) as ExpenseItemValue[];
    const kept = rows.filter((item) => item?.name?.trim() || item?.amount);
    if (kept.length !== rows.length) {
      form.setFieldValue('expense_items', kept.length > 0 ? kept : undefined);
    }
  }, [form]);

  useEffect(() => {
    const handlePointerDown = (event: MouseEvent) => {
      if (expenseItemsRef.current?.contains(event.target as Node)) return;
      // 等这次点击的其它处理执行完再回收
      window.setTimeout(dropEmptyRows, 0);
    };
    document.addEventListener('mousedown', handlePointerDown);
    return () => document.removeEventListener('mousedown', handlePointerDown);
  }, [dropEmptyRows]);

  // 联系电话默认取账号电话，用户可自行修改
  useEffect(() => {
    if (user?.phone) form.setFieldsValue({ contact_phone: user.phone });
  }, [user?.phone, form]);

  function addFiles(files: File[]) {
    if (files.length === 0) return;
    const accepted: PickedDoc[] = [];
    const rejected: string[] = [];
    files.forEach((file) => {
      const ext = file.name.split('.').pop()?.toLowerCase() ?? '';
      if (!SUPPORTED_EXTS.has(ext)) {
        rejected.push(file.name);
        return;
      }
      accepted.push({
        uid: `${file.name}-${file.size}-${file.lastModified}-${Math.random().toString(36).slice(2, 8)}`,
        name: file.name,
        size: file.size,
        file,
        thumbUrl: fileKind(file.name) === 'image' ? URL.createObjectURL(file) : undefined,
        uploaded: false,
      });
    });
    setError(
      rejected.length > 0
        ? `以下文件格式不支持，请改为 PDF、图片、Word、Excel 或文本文件：${rejected.join('、')}`
        : '',
    );
    if (accepted.length > 0) setDocs((current) => [...current, ...accepted]);
  }

  function removeDoc(uid: string) {
    setDocs((current) => {
      const target = current.find((doc) => doc.uid === uid);
      if (target?.thumbUrl) URL.revokeObjectURL(target.thumbUrl);
      return current.filter((doc) => doc.uid !== uid);
    });
  }

  function casePayload(values: Reimbursement) {
    return {
      employee_id: userId,
      category: values.category,
      amount: values.amount,
      description: values.description?.trim() ?? '',
      expense_date: values.expense_date ? values.expense_date.format('YYYY-MM-DD') : null,
      expense_items: (values.expense_items ?? [])
        .filter((item) => item && (item.name?.trim() || item.amount))
        .map((item) => ({ name: item.name?.trim() ?? '', amount: Number(item.amount ?? 0) })),
      payee_account: values.payee_account?.trim() ?? '',
      payee_bank: values.payee_bank?.trim() ?? '',
      contact_phone: values.contact_phone?.trim() ?? '',
    };
  }

  // 上传尚未入库的凭证：不指定类型，由后端按文件名与内容自动识别
  async function uploadPending(caseId: string): Promise<PickedDoc[]> {
    let current = docs;
    for (const doc of docs.filter((item) => !item.uploaded)) {
      const result = await api.uploadDocument(caseId, doc.file);
      current = current.map((item) =>
        item.uid === doc.uid
          ? { ...item, uploaded: true, detectedType: result.document_type }
          : item,
      );
      setDocs(current);
    }
    return current;
  }

  // 由后端识别结果判断还缺哪几类凭证
  async function missingMaterials(caseId: string, category_: Category): Promise<string[]> {
    const detail = await api.getCase(caseId);
    const present = new Set(detail.documents.map((doc) => doc.type));
    return MATERIALS[category_]
      .filter(([type]) => !present.has(type))
      .map(([, label]) => label);
  }

  // 暂存：保存当前填写内容（含已选凭证），不发审核
  async function saveDraft() {
    setError('');
    setNotice('');
    let values: Reimbursement;
    try {
      values = await form.validateFields();
    } catch {
      return; // 字段缺失已在表单内提示
    }
    setSaving(true);
    try {
      let saved = draft;
      if (!saved) {
        const created = await api.createCase(casePayload(values));
        saved = { id: created.id };
        setDraft(saved);
      }
      await uploadPending(saved.id);
      setNotice('已暂存，稍后可直接点击「提交审核」继续，也可在案件列表查看。');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  async function submit(values: Reimbursement) {
    setError('');
    setNotice('');
    if (docs.length === 0) {
      Modal.warning({
        title: '还不能提交',
        okText: '知道了',
        content: '请先上传报销凭证，系统会自动识别凭证类型。',
      });
      return;
    }
    setSubmitting(true);
    try {
      let saved = draft;
      if (!saved) {
        const created = await api.createCase(casePayload(values));
        saved = { id: created.id };
        setDraft(saved);
      }
      await uploadPending(saved.id);
      const missing = await missingMaterials(saved.id, values.category);
      if (missing.length > 0) {
        Modal.warning({
          title: '还不能提交',
          okText: '知道了',
          content: (
            <div>
              <p>系统未识别到以下必需凭证，请补充上传：</p>
              <ol style={{ margin: '6px 0 0', paddingLeft: 20 }}>
                {missing.map((label) => <li key={label}>{label}</li>)}
              </ol>
            </div>
          ),
        });
        return;
      }
      const result = await api.runCase(saved.id, { auto_submit: false, mode: 'single_agent_verifier' });
      navigate(`/cases/${saved.id}`, {
        state: { flash: result.errors?.length ? '报销已保存，请查看审核结果。' : '已提交报销，请查看处理进度。' },
      });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  function submitFailed({ errorFields }: { errorFields: { name: (string | number)[]; errors: string[] }[] }) {
    const labels: Record<string, string> = {
      category: '报销类型',
      amount: '申请金额',
      expense_date: '费用发生日期',
      description: '报销事由',
      payee_account: '收款账户',
      payee_bank: '开户行',
      contact_phone: '联系电话',
      expense_items: '费用明细',
    };
    const names = Array.from(new Set(errorFields.map((field) => labels[String(field.name[0])] ?? '必填项')));
    Modal.warning({
      title: '还不能提交',
      okText: '知道了',
      content: (
        <div>
          <p>请先补齐以下信息：</p>
          <ol style={{ margin: '6px 0 0', paddingLeft: 20 }}>
            {names.map((name) => <li key={name}>{name}</li>)}
          </ol>
        </div>
      ),
    });
  }

  return (
    <div className="page page--narrow">
      <header className="page-toolbar"><h1>报销申请</h1></header>
      {error && <Alert type="error" showIcon message={error} />}
      {notice && <Alert type="success" showIcon message={notice} />}
      <Form
        form={form}
        layout="vertical"
        initialValues={{ category: 'travel' }}
        onFinish={(values) => void submit(values)}
        onFinishFailed={submitFailed}
      >
        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          <Card title="报销信息">
            <div className="apply-applicant">
              <div><span>姓名</span><strong>{user?.display_name || '—'}</strong></div>
              <div><span>部门</span><strong>{user?.department_name || '—'}</strong></div>
              <div>
                <span className="apply-applicant__required">电话</span>
                <Form.Item
                  name="contact_phone"
                  rules={[{ required: true, message: '请输入联系电话' }]}
                  style={{ marginBottom: 0 }}
                >
                  <Input
                    className="apply-applicant__input"
                    maxLength={32}
                    disabled={Boolean(draft) || submitting}
                    placeholder="请输入联系电话"
                  />
                </Form.Item>
              </div>
            </div>
            <Row gutter={16}>
              <Col xs={24} sm={12} md={8}>
                <Form.Item name="category" label="报销类型" rules={[{ required: true }]}>
                  <Select disabled={Boolean(draft) || submitting} options={(Object.keys(MATERIALS) as Category[]).map(
                    (value) => ({ value, label: categoryLabel(value) }),
                  )} />
                </Form.Item>
              </Col>
              <Col xs={24} sm={12} md={8}>
                <Form.Item name="amount" label="申请金额（价税合计）" rules={[{ required: true, message: '请输入申请金额' }]}>
                  <InputNumber
                    min={0.01}
                    precision={2}
                    controls={false}
                    disabled={Boolean(draft) || submitting}
                    placeholder="请输入金额"
                    style={{ width: '100%' }}
                  />
                </Form.Item>
              </Col>
              <Col xs={24} sm={12} md={8}>
                <Form.Item
                  name="expense_date"
                  label="费用发生日期"
                  rules={[{ required: true, message: '请选择费用发生日期' }]}
                >
                  <DatePicker
                    style={{ width: '100%' }}
                    disabled={Boolean(draft) || submitting}
                    placeholder="选择日期"
                  />
                </Form.Item>
              </Col>
              <Col xs={24} sm={12} md={8}>
                <Form.Item
                  name="description"
                  label="报销事由"
                  rules={[{ required: true, message: '请填写报销事由' }]}
                >
                  <Input.TextArea
                    autoSize={{ minRows: 1, maxRows: 4 }}
                    disabled={Boolean(draft) || submitting}
                    placeholder="例如：××地出差费用"
                  />
                </Form.Item>
              </Col>
              <Col xs={24} sm={12} md={8}>
                <Form.Item
                  name="payee_account"
                  label="收款账户"
                  rules={[{ required: true, message: '请填写收款账户' }]}
                >
                  <Input
                    maxLength={64}
                    disabled={Boolean(draft) || submitting}
                    placeholder="银行卡号或对公账号"
                  />
                </Form.Item>
              </Col>
              <Col xs={24} sm={12} md={8}>
                <Form.Item
                  name="payee_bank"
                  label="开户行"
                  rules={[{ required: true, message: '请填写开户行' }]}
                >
                  <Input
                    maxLength={128}
                    disabled={Boolean(draft) || submitting}
                    placeholder="例如：××银行××地分行"
                  />
                </Form.Item>
              </Col>
            </Row>
            <Form.List
              name="expense_items"
              rules={[
                {
                  validator: async (_, items: ExpenseItemValue[] | undefined) => {
                    const rows = items ?? [];
                    if (rows.length === 0) throw new Error('请至少填写一条费用明细');
                    if (rows.some((item) => !item?.name?.trim() || !item?.amount)) {
                      throw new Error('请填写每条明细的项目名称与金额');
                    }
                  },
                },
              ]}
            >
              {(fields, { add, remove }, { errors }) => {
                return (
                <div className="expense-items" ref={expenseItemsRef}>
                  <div className="expense-items__head">
                    <span className="apply-applicant__required">费用明细</span>
                    <Button
                      size="small"
                      type="dashed"
                      disabled={Boolean(draft) || submitting}
                      onClick={() => {
                        // 已有空行时先清掉空行，避免重复点击堆出多条空白明细
                        const current = (form.getFieldValue('expense_items') ?? []) as ExpenseItemValue[];
                        for (let index = current.length - 1; index >= 0; index -= 1) {
                          const item = current[index];
                          if (!item?.name?.trim() && !item?.amount) remove(index);
                        }
                        // 标记期间不做空行回收，避免刚加的空行被失焦逻辑立刻删掉
                        keepEmptyRowRef.current = true;
                        add({});
                        window.setTimeout(() => {
                          keepEmptyRowRef.current = false;
                        }, 400);
                      }}
                    >
                      添加明细
                    </Button>
                  </div>
                  <Form.ErrorList errors={errors} />
                  {fields.length === 0 ? (
                    <p className="expense-items__empty">可按项目逐条填写费用构成，例如：机票、住宿、市内交通。</p>
                  ) : (
                    fields.map((field, index) => (
                      <Row gutter={8} key={field.key} wrap={false} className="expense-items__row">
                        <Col flex="26px" className="expense-items__index">{index + 1}</Col>
                        <Col flex="auto">
                          <Form.Item name={[field.name, 'name']} noStyle>
                            <Input
                              maxLength={64}
                              disabled={Boolean(draft) || submitting}
                              placeholder="项目名称，如：住宿"
                              onBlur={dropEmptyRows}
                            />
                          </Form.Item>
                        </Col>
                        <Col flex="170px">
                          <Form.Item name={[field.name, 'amount']} noStyle>
                            <InputNumber
                              min={0}
                              precision={2}
                              controls={false}
                              disabled={Boolean(draft) || submitting}
                              placeholder="金额"
                              style={{ width: '100%' }}
                              onBlur={dropEmptyRows}
                            />
                          </Form.Item>
                        </Col>
                        <Col flex="56px">
                          <Button
                            type="text"
                            danger
                            disabled={Boolean(draft) || submitting}
                            onClick={() => remove(field.name)}
                          >
                            删除
                          </Button>
                        </Col>
                      </Row>
                    ))
                  )}
                </div>
                );
              }}
            </Form.List>
            <div className="expense-items apply-docs">
              <div className="expense-items__head">
                <span className="apply-applicant__required">报销凭证</span>
                <span className="expense-items__hint">支持 PDF、图片、Word、Excel、文本，类型由系统自动识别</span>
              </div>
              <Upload.Dragger
                multiple
                accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp,.tiff,.txt,.md,.csv,.docx,.xlsx"
                beforeUpload={(file) => {
                  addFiles([file as unknown as File]);
                  return false;
                }}
                fileList={[]}
                showUploadList={false}
                disabled={submitting}
                className="apply-drop"
              >
                <span className="apply-drop__icon" aria-hidden="true">
                  <svg
                    viewBox="0 0 24 24"
                    width="24"
                    height="24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.6"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d="M12 16V4" />
                    <path d="m7 9 5-5 5 5" />
                    <path d="M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3" />
                  </svg>
                </span>
                <p className="apply-drop__title">拖拽文件到此处，或点击选择</p>
                <p className="apply-drop__hint">可一次拖入多个文件，无需选择类型，系统自动识别归类</p>
              </Upload.Dragger>
              {docs.length > 0 && (
                <div className="upload-cards">
                  {docs.map((doc) => {
                    const kind = fileKind(doc.name);
                    const badge = DOC_BADGES[kind];
                    return (
                      <div
                        className="upload-card"
                        key={doc.uid}
                        role="button"
                        tabIndex={0}
                        onClick={() => setPreviewDoc(doc)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' || event.key === ' ') setPreviewDoc(doc);
                        }}
                      >
                        <button
                          type="button"
                          className="upload-card__close"
                          aria-label={`删除 ${doc.name}`}
                          onClick={(event) => {
                            event.stopPropagation();
                            removeDoc(doc.uid);
                          }}
                        >
                          ×
                        </button>
                        <div className="upload-card__body">
                          <p className="upload-card__name" title={doc.name}>{doc.name}</p>
                          <span className="upload-card__size">
                            {formatSize(doc.size)}
                            {doc.uploaded && doc.detectedType ? ` · ${documentTypeLabel(doc.detectedType)}` : ''}
                          </span>
                        </div>
                        {kind === 'image' && doc.thumbUrl ? (
                          <img className="upload-card__thumb" src={doc.thumbUrl} alt={doc.name} />
                        ) : (
                          <span className={`doc-badge ${badge.className}`}>{badge.text}</span>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </Card>
          <div className="form-actions">
            <Button onClick={() => void saveDraft()} loading={saving} disabled={submitting}>
              暂存
            </Button>
            <Button type="primary" htmlType="submit" loading={submitting}>
              提交审核
            </Button>
          </div>
        </Space>
      </Form>
      <Modal
        open={Boolean(previewDoc)}
        title={previewDoc?.name}
        footer={null}
        width="82vw"
        centered
        destroyOnHidden
        onCancel={() => setPreviewDoc(null)}
      >
        {previewDoc && <DocPreview doc={previewDoc} />}
      </Modal>
    </div>
  );
}
