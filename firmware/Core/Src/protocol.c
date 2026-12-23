#include "protocol.h"
#include "usbd_cdc_if.h"
#include "main.h"
#include <string.h>

/* main.c icinde tanimli global degisken ve fonksiyonlara erisim */
extern void     App_HandleCommand(uint8_t cmd, uint8_t seq,
                                  const uint8_t *data, uint8_t len,
                                  uint8_t *resp_cmd, uint8_t *resp_data,
                                  uint8_t *resp_len);

volatile ProtoStats_t g_proto_stats = {0};

/* ==================== RING BUFFER (256 BYTE) ==================== */
static volatile uint8_t  rb_buf[PROTO_RB_SIZE];
static volatile uint16_t rb_head = 0;
static volatile uint16_t rb_tail = 0;

void Proto_PushBytes(const uint8_t *buf, uint16_t len)
{
  for (uint16_t i = 0; i < len; i++)
  {
    uint16_t next = (uint16_t)((rb_head + 1U) & (PROTO_RB_SIZE - 1U));
    if (next == rb_tail)
    {
      g_proto_stats.rb_overflows++;
      break; /* Tampon doluysa ustune yazma */
    }
    rb_buf[rb_head] = buf[i];
    rb_head = next;
  }
}

static uint8_t rb_pop(uint8_t *out)
{
  if (rb_head == rb_tail) return 0;
  *out = rb_buf[rb_tail];
  rb_tail = (uint16_t)((rb_tail + 1U) & (PROTO_RB_SIZE - 1U));
  return 1;
}

/* ==================== CRC-16 / CCITT-FALSE ==================== */
uint16_t Proto_CRC16(const uint8_t *data, uint16_t len)
{
  uint16_t crc = 0xFFFFU;
  for (uint16_t i = 0; i < len; i++)
  {
    crc ^= ((uint16_t)data[i] << 8);
    for (uint8_t b = 0; b < 8U; b++)
    {
      if (crc & 0x8000U)
        crc = (uint16_t)((crc << 1) ^ 0x1021U);
      else
        crc = (uint16_t)(crc << 1);
    }
  }
  return crc;
}

/* ==================== NON-BLOCKING TX BUFFER ==================== */
static uint8_t  tx_buf[64];
static uint16_t tx_len     = 0;
static uint8_t  tx_pending = 0;

static void Proto_TryFlushTx(void)
{
  if (!tx_pending) return;
  if (CDC_Transmit_FS(tx_buf, tx_len) == USBD_OK)
  {
    tx_pending = 0;
  }
  else
  {
    g_proto_stats.tx_busy_retries++;
  }
}

static void Proto_SendFrame(uint8_t cmd, uint8_t seq, const uint8_t *data, uint8_t len)
{
  if (len > PROTO_MAX_PAYLOAD) return;

  tx_buf[0] = PROTO_SOF1;
  tx_buf[1] = PROTO_SOF2;
  tx_buf[2] = cmd;
  tx_buf[3] = seq;
  tx_buf[4] = len;
  if (len > 0 && data != NULL)
  {
    memcpy(&tx_buf[5], data, len);
  }

  /* CRC16: CMD + SEQ + LEN + DATA uzerinden hesaplanir (Little-Endian) */
  uint16_t crc = Proto_CRC16(&tx_buf[2], (uint16_t)(3U + len));
  tx_buf[5U + len] = (uint8_t)(crc & 0xFFU);
  tx_buf[6U + len] = (uint8_t)((crc >> 8) & 0xFFU);

  tx_len     = (uint16_t)(7U + len);
  tx_pending = 1;
  Proto_TryFlushTx();
}

/* ==================== PACKET PARSER STATE MACHINE ==================== */
typedef enum {
  ST_SOF1 = 0,
  ST_SOF2,
  ST_CMD,
  ST_SEQ,
  ST_LEN,
  ST_DATA,
  ST_CRC_L,
  ST_CRC_H
} ParseState_t;

static ParseState_t p_state = ST_SOF1;
static uint8_t      p_buf[3U + PROTO_MAX_PAYLOAD]; /* CMD, SEQ, LEN, DATA */
static uint8_t      p_len   = 0;
static uint8_t      p_idx   = 0;
static uint16_t     p_crc   = 0;

void Proto_Process(void)
{
  /* Once bekleyen (USBD_BUSY kalmis) yanit varsa gondermeyi dene */
  Proto_TryFlushTx();

  uint8_t b;
  while (rb_pop(&b))
  {
    switch (p_state)
    {
      case ST_SOF1:
        if (b == PROTO_SOF1) p_state = ST_SOF2;
        break;

      case ST_SOF2:
        if (b == PROTO_SOF2)      p_state = ST_CMD;
        else if (b != PROTO_SOF1) p_state = ST_SOF1;
        break;

      case ST_CMD:
        p_buf[0] = b;
        p_state  = ST_SEQ;
        break;

      case ST_SEQ:
        p_buf[1] = b;
        p_state  = ST_LEN;
        break;

      case ST_LEN:
        p_buf[2] = b;
        p_len    = b;
        p_idx    = 0;
        if (p_len > PROTO_MAX_PAYLOAD)
        {
          p_state = ST_SOF1; /* Gecersiz uzunluk -> senkronizasyonu sifirla */
        }
        else if (p_len == 0)
        {
          p_state = ST_CRC_L;
        }
        else
        {
          p_state = ST_DATA;
        }
        break;

      case ST_DATA:
        p_buf[3U + p_idx] = b;
        p_idx++;
        if (p_idx >= p_len) p_state = ST_CRC_L;
        break;

      case ST_CRC_L:
        p_crc   = b;
        p_state = ST_CRC_H;
        break;

      case ST_CRC_H:
      {
        p_crc |= ((uint16_t)b << 8);
        uint16_t calc = Proto_CRC16(p_buf, (uint16_t)(3U + p_len));
        if (calc == p_crc)
        {
          g_proto_stats.rx_packets++;
          uint8_t resp_cmd = (uint8_t)(p_buf[0] | RESP_FLAG);
          uint8_t resp_data[PROTO_MAX_PAYLOAD];
          uint8_t resp_len = 0;

          App_HandleCommand(p_buf[0], p_buf[1], &p_buf[3], p_len,
                            &resp_cmd, resp_data, &resp_len);
          Proto_SendFrame(resp_cmd, p_buf[1], resp_data, resp_len);
        }
        else
        {
          g_proto_stats.crc_errors++;
        }
        p_state = ST_SOF1;
        break;
      }
    }
  }
}
