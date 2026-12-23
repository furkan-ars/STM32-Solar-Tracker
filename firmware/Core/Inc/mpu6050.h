#ifndef INC_MPU6050_H_
#define INC_MPU6050_H_

#include "stm32f4xx_hal.h"
#include <stdint.h>

/* MPU6050 I2C 7-bit adresi 0x68 -> STM32 HAL sola 1 bit kaydirilmis (0xD0) ister */
#define MPU6050_I2C_ADDR        (0x68U << 1)

/* MPU6050 temel register adresleri (Datasheet) */
#define MPU6050_REG_CONFIG      0x1AU  /* Dijital alcak geciren filtre (DLPF) */
#define MPU6050_REG_ACCEL_CFG   0x1CU  /* Ivmeolcer araligi (+/- 2g) */
#define MPU6050_REG_ACCEL_XOUT  0x3BU  /* 6 byte ivme verisi baslangici */
#define MPU6050_REG_PWR_MGMT_1  0x6BU  /* Guc yonetimi (uykudan uyandirma) */
#define MPU6050_REG_WHO_AM_I    0x75U  /* Kimlik registeri (0x68 doner) */

typedef struct {
  uint8_t  present;       /* 1: MPU6050 algilandi, 0: bagli degil */
  uint8_t  busy;          /* 1: I2C IT okuma devam ediyor */
  uint8_t  data_ready;    /* 1: Yeni 6 byte veri kesmeden geldi */
  uint8_t  raw_buf[6];    /* AX_H, AX_L, AY_H, AY_L, AZ_H, AZ_L */
  float    pitch_deg;     /* Hesaplanan Pitch acisi (derece) */
  float    roll_deg;      /* Hesaplanan Roll acisi (derece) */
  uint32_t read_count;    /* Basarili I2C okuma sayaci */
  uint32_t err_count;     /* I2C hata sayaci */
} MPU6050_t;

/* Sadece acilista 1 kez cagirilir (uyandirma ve +/-2g yapilandirma) */
uint8_t MPU6050_Init(I2C_HandleTypeDef *hi2c, MPU6050_t *dev);

/* Ana donguden 50 Hz'de bloklamadan I2C kesmeli okuma baslatir */
void    MPU6050_StartRead_IT(I2C_HandleTypeDef *hi2c, MPU6050_t *dev);

/* I2C kesmesi bitince ham veriden Pitch ve Roll acilarini hesaplar */
void    MPU6050_ProcessData(MPU6050_t *dev);

#endif /* INC_MPU6050_H_ */
