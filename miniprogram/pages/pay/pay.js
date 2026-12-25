const app = getApp();

Page({
  data: {
    orderNo: '',
    loading: true,
    paying: false,
    errorMsg: '',
    order: {}
  },

  onLoad(options) {
    let orderNo = (options && options.order) ? decodeURIComponent(options.order) : '';
    if (!orderNo && options && options.scene) {
      const sc = decodeURIComponent(options.scene);
      const m = sc.match(/ZY\d+/i);
      if (m) orderNo = m[0];
    }
    if (!orderNo) {
      this.setData({ loading: false, errorMsg: '未获取到订单号，请返回重新提交报名。' });
      return;
    }
    this.setData({ orderNo });
    this.fetchOrder(options && options.auto === '1');
  },

  fetchOrder(autoPay) {
    this.setData({ loading: true, errorMsg: '' });
    wx.request({
      url: `${app.globalData.apiBase}/api/orders/${encodeURIComponent(this.data.orderNo)}/pay-info`,
      method: 'GET',
      success: (res) => {
        if (res.statusCode !== 200 || !res.data) {
          this.setData({ errorMsg: '订单不存在或已失效，请返回重新报名。' });
          return;
        }
        const info = res.data;
        if (info.status === 'EXPIRED') {
          this.setData({ errorMsg: `订单 ${info.order_no} 已超时关闭，请返回重新提交报名。` });
          return;
        }
        this.setData({ order: info });
        if (autoPay && info.status === 'PENDING') {
          this.onPayNow();
        }
      },
      fail: () => {
        this.setData({ errorMsg: '网络连接失败，请稍后重试。' });
      },
      complete: () => {
        this.setData({ loading: false });
      }
    });
  },

  onPayNow() {
    if (this.data.paying) return;
    this.setData({ paying: true });
    wx.login({
      success: (loginRes) => {
        if (!loginRes.code) {
          this.setData({ paying: false });
          wx.showToast({ title: '获取微信登录凭证失败', icon: 'none' });
          return;
        }
        wx.request({
          url: `${app.globalData.apiBase}/api/orders/${encodeURIComponent(this.data.orderNo)}/jsapi-pay`,
          method: 'POST',
          header: { 'Content-Type': 'application/json' },
          data: { code: loginRes.code },
          success: (res) => {
            if (res.statusCode !== 200 || !res.data) {
              const msg = (res.data && res.data.detail) ? String(res.data.detail) : '拉起支付失败，请稍后重试';
              wx.showModal({ title: '支付未拉起', content: msg, showCancel: false });
              this.setData({ paying: false });
              return;
            }
            if (res.data.already_paid) {
              this.setData({ paying: false });
              this.fetchOrder(false);
              return;
            }
            const p = res.data.pay_params;
            wx.requestPayment({
              timeStamp: p.timeStamp,
              nonceStr: p.nonceStr,
              package: p.package,
              signType: p.signType || 'RSA',
              paySign: p.paySign,
              success: () => {
                wx.showToast({ title: '支付成功', icon: 'success' });
                this.pollUntilPaid(0);
              },
              fail: (err) => {
                this.setData({ paying: false });
                if (err && err.errMsg && err.errMsg.indexOf('cancel') >= 0) {
                  wx.showToast({ title: '已取消支付', icon: 'none' });
                } else {
                  wx.showModal({ title: '支付未完成', content: (err && err.errMsg) || '请重试', showCancel: false });
                }
              }
            });
          },
          fail: () => {
            this.setData({ paying: false });
            wx.showToast({ title: '请求支付参数失败', icon: 'none' });
          }
        });
      },
      fail: () => {
        this.setData({ paying: false });
        wx.showToast({ title: '微信登录失败', icon: 'none' });
      }
    });
  },

  pollUntilPaid(attempt) {
    wx.request({
      url: `${app.globalData.apiBase}/api/orders/${encodeURIComponent(this.data.orderNo)}/pay-info`,
      method: 'GET',
      success: (res) => {
        if (res.statusCode === 200 && res.data && res.data.status === 'PAID') {
          this.setData({ order: res.data, paying: false });
          return;
        }
        if (attempt < 6) {
          setTimeout(() => this.pollUntilPaid(attempt + 1), 1200);
        } else {
          this.setData({ paying: false });
          this.fetchOrder(false);
        }
      },
      fail: () => {
        this.setData({ paying: false });
      }
    });
  },

  onRefreshStatus() {
    this.fetchOrder(false);
  },

  onCopyTicket() {
    const code = this.data.order.ticket_code || '';
    if (!code) return;
    wx.setClipboardData({
      data: code,
      success: () => wx.showToast({ title: '已复制电子凭证号', icon: 'success' })
    });
  },

  onBackHome() {
    wx.reLaunch({ url: '/pages/index/index' });
  }
});
