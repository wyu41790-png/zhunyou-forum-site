const app = getApp();

const PRICES = { 1: 600, 2: 550, 3: 500, 4: 450, 5: 430 };

function cleanPhone(raw) {
  let s = String(raw || '').trim().replace(/[\s\-]/g, '');
  if (s.startsWith('+86')) s = s.slice(3);
  else if (s.startsWith('86') && s.length === 13) s = s.slice(2);
  return s;
}

Page({
  data: {
    maxSeats: 80,
    remainingSeats: 80,
    peopleCount: 1,
    unitPrice: 600,
    totalAmount: 600,
    needInvoice: false,
    submitting: false,
    resumeOrderNo: '',
    form: {
      name: '',
      phone: '',
      wechat: '',
      email: '',
      affiliation: '',
      invoice_title: '',
      invoice_tax_id: '',
      invoice_email: '',
      question_note: ''
    },
    companions: []
  },

  onLoad() {
    this.loadQuota();
  },

  onShow() {
    this.loadQuota();
  },

  loadQuota() {
    wx.request({
      url: `${app.globalData.apiBase}/api/quota`,
      method: 'GET',
      success: (res) => {
        if (res.statusCode === 200 && res.data) {
          this.setData({
            maxSeats: res.data.max_seats || 80,
            remainingSeats: typeof res.data.remaining_seats === 'number' ? res.data.remaining_seats : 80
          });
        }
      }
    });
  },

  onFieldInput(e) {
    const field = e.currentTarget.dataset.field;
    this.setData({ [`form.${field}`]: e.detail.value });
  },

  onCompInput(e) {
    const idx = e.currentTarget.dataset.idx;
    const field = e.currentTarget.dataset.field;
    this.setData({ [`companions[${idx}].${field}`]: e.detail.value });
  },

  onSelectPeople(e) {
    const n = Number(e.currentTarget.dataset.n) || 1;
    const needed = Math.max(0, n - 1);
    const prev = this.data.companions || [];
    const nextComp = [];
    for (let i = 0; i < needed; i++) {
      nextComp.push(prev[i] || { idx: i, name: '', phone: '', wechat: '', affiliation: '' });
    }
    const unit = PRICES[n] || 600;
    this.setData({
      peopleCount: n,
      unitPrice: unit,
      totalAmount: unit * n,
      companions: nextComp
    });
  },

  onToggleInvoice() {
    this.setData({ needInvoice: !this.data.needInvoice });
  },

  onResumeInput(e) {
    this.setData({ resumeOrderNo: e.detail.value });
  },

  onGoResume() {
    const no = String(this.data.resumeOrderNo || '').trim().toUpperCase();
    if (!/^ZY\d+$/.test(no)) {
      wx.showToast({ title: '请输入正确订单号', icon: 'none' });
      return;
    }
    wx.navigateTo({ url: `/pages/pay/pay?order=${encodeURIComponent(no)}` });
  },

  onSubmitOrder() {
    if (this.data.submitting) return;
    const f = this.data.form;
    const phone = cleanPhone(f.phone);
    const email = String(f.email || '').trim();
    if (!f.name.trim() || !/^1[3-9]\d{9}$/.test(phone) || !f.wechat.trim() || !f.affiliation.trim()) {
      wx.showToast({ title: '请完整填写主报名人信息', icon: 'none' });
      return;
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      wx.showToast({ title: '请填写正确的电子邮箱', icon: 'none' });
      return;
    }

    const comps = [];
    for (let i = 0; i < this.data.companions.length; i++) {
      const c = this.data.companions[i];
      const cp = cleanPhone(c.phone);
      if (!c.name.trim() || !/^1[3-9]\d{9}$/.test(cp) || !c.wechat.trim() || !c.affiliation.trim()) {
        wx.showToast({ title: `请补全同行伙伴 ${i + 1} 信息`, icon: 'none' });
        return;
      }
      comps.push({
        name: c.name.trim(),
        phone: cp,
        wechat: c.wechat.trim(),
        affiliation: c.affiliation.trim()
      });
    }

    this.setData({ submitting: true });
    wx.request({
      url: `${app.globalData.apiBase}/api/orders`,
      method: 'POST',
      header: { 'Content-Type': 'application/json' },
      data: {
        name: f.name.trim(),
        phone,
        wechat: f.wechat.trim(),
        email,
        affiliation: f.affiliation.trim(),
        people_count: this.data.peopleCount,
        companions: comps,
        channel: 'wechat',
        pay_scene: 'jsapi',
        need_invoice: this.data.needInvoice,
        invoice_title: f.invoice_title.trim(),
        invoice_tax_id: f.invoice_tax_id.trim(),
        invoice_email: f.invoice_email.trim(),
        question_note: f.question_note.trim(),
        companions_note: ''
      },
      success: (res) => {
        if (res.statusCode !== 200 || !res.data || !res.data.order_no) {
          const msg = (res.data && res.data.detail) ? String(res.data.detail) : '提交失败，请检查填写内容';
          wx.showModal({ title: '提交未通过', content: msg, showCancel: false });
          return;
        }
        wx.navigateTo({
          url: `/pages/pay/pay?order=${encodeURIComponent(res.data.order_no)}&auto=1`
        });
      },
      fail: () => {
        wx.showToast({ title: '网络连接失败，请稍后重试', icon: 'none' });
      },
      complete: () => {
        this.setData({ submitting: false });
      }
    });
  }
});
