#ifndef INC_PROTOCOL_H_
#define INC_PROTOCOL_H_

#include <stdint.h>

/* Paket baslangic baytlari (SOF) */
#define PROTO_SOF1           0xAAU
#define PROTO_SOF2           0x55U

/* Master -> Slave Komut ID'leri */
#define CMD_PING             0x01U
#define CMD_GET_TELEMETRY    0x02U
#define CMD_SET_MODE         0x03U
#define CMD_SET_ANGLE        0x04U
#define CMD_STOP             0x05U
#define CMD_RESUME           0x06U
#define CMD_SET_THRESHOLD    0x07U

/* Slave -> Master Yanit ID'leri (Komut | 0x80, hata = 0xFF) */
#define RESP_FLAG            0x80U
#define RESP_NACK            0xFFU

/* Tampon boyutlari */
#define PROTO_RB_SIZE        256U   /* Ring Buffer boyutu (2'nin kuvveti) */
#define PROTO_MAX_PAYLOAD    32U
#define TELEMETRY_PAYLOAD_LEN 24U   /* <BB6H2h2B2h = 24 byte (paket = 31 byte) */

/* Protokol hata ve istatistik sayaclari (Live Expressions'tan izlenebilir) */
typedef struct {
  uint32_t rx_packets;
  uint32_t crc_errors;
  uint32_t rb_overflows;
  uint32_t tx_busy_retries;
} ProtoStats_t;

extern volatile ProtoStats_t g_proto_stats;

/* USB CDC alma kesmesinden (CDC_Receive_FS) Ring Buffer'a veri yazar */
void     Proto_PushBytes(const uint8_t *buf, uint16_t len);

/* Ana dongude cagrilir: Ring Buffer'i cozer, komutlari uygular, yanit yollar */
void     Proto_Process(void);

/* CRC-16/CCITT-FALSE (Poly 0x1021, Init 0xFFFF, "123456789" -> 0x29B1) */
uint16_t Proto_CRC16(const uint8_t *data, uint16_t len);

#endif /* INC_PROTOCOL_H_ */
