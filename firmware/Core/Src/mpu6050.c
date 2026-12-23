#include "mpu6050.h"
#include <math.h>
#include <string.h>

#define RAD_TO_DEG  57.2957795f

uint8_t MPU6050_Init(I2C_HandleTypeDef *hi2c, MPU6050_t *dev)
{
  memset(dev, 0, sizeof(MPU6050_t));

  /* 1. Cihaz I2C hattinda hazir mi? (Kisa 20 ms kontrol, sadece acilista) */
  if (HAL_I2C_IsDeviceReady(hi2c, MPU6050_I2C_ADDR, 2, 20) != HAL_OK)
  {
    dev->present = 0;
    return 0;
  }

  /* 2. WHO_AM_I (0x75) dogrulamasi: MPU6050 (0x68) veya muadil klonlar (0x70/0x72/0x98) */
  uint8_t who_am_i = 0;
  if (HAL_I2C_Mem_Read(hi2c, MPU6050_I2C_ADDR, MPU6050_REG_WHO_AM_I,
                       I2C_MEMADD_SIZE_8BIT, &who_am_i, 1, 20) != HAL_OK)
  {
    dev->present = 0;
    return 0;
  }

  if (who_am_i != 0x68U && who_am_i != 0x70U &&
      who_am_i != 0x72U && who_am_i != 0x98U)
  {
    dev->present = 0;
    return 0;
  }

  /* 3. PWR_MGMT_1 = 0x00 -> Uykudan uyandir (Dahili 8 MHz / PLL) */
  uint8_t data = 0x00U;
  HAL_I2C_Mem_Write(hi2c, MPU6050_I2C_ADDR, MPU6050_REG_PWR_MGMT_1,
                    I2C_MEMADD_SIZE_8BIT, &data, 1, 20);

  /* 4. ACCEL_CONFIG = 0x00 -> +/- 2g olcum araligi (16384 LSB/g) */
  data = 0x00U;
  HAL_I2C_Mem_Write(hi2c, MPU6050_I2C_ADDR, MPU6050_REG_ACCEL_CFG,
                    I2C_MEMADD_SIZE_8BIT, &data, 1, 20);

  /* 5. CONFIG = 0x03 -> Donanimsal DLPF (~44 Hz) ile titresim bastirma */
  data = 0x03U;
  HAL_I2C_Mem_Write(hi2c, MPU6050_I2C_ADDR, MPU6050_REG_CONFIG,
                    I2C_MEMADD_SIZE_8BIT, &data, 1, 20);

  dev->present = 1;
  return 1;
}

void MPU6050_StartRead_IT(I2C_HandleTypeDef *hi2c, MPU6050_t *dev)
{
  /* Cihaz yoksa veya onceki I2C aktarimi suruyorsa yeni okuma baslatma */
  if (!dev->present || dev->busy)
  {
    return;
  }

  dev->busy = 1;
  if (HAL_I2C_Mem_Read_IT(hi2c, MPU6050_I2C_ADDR, MPU6050_REG_ACCEL_XOUT,
                          I2C_MEMADD_SIZE_8BIT, dev->raw_buf, 6) != HAL_OK)
  {
    dev->busy = 0;
    dev->err_count++;
  }
}

void MPU6050_ProcessData(MPU6050_t *dev)
{
  /* 6 byte Big-Endian ham veriyi 16-bit isaretli tam sayiya cevir */
  int16_t raw_ax = (int16_t)((dev->raw_buf[0] << 8) | dev->raw_buf[1]);
  int16_t raw_ay = (int16_t)((dev->raw_buf[2] << 8) | dev->raw_buf[3]);
  int16_t raw_az = (int16_t)((dev->raw_buf[4] << 8) | dev->raw_buf[5]);

  /* +/- 2g icin g birimine donustur */
  float ax = (float)raw_ax / 16384.0f;
  float ay = (float)raw_ay / 16384.0f;
  float az = (float)raw_az / 16384.0f;

  /* Statik egim acilari (derece) */
  dev->roll_deg  = atan2f(ay, az) * RAD_TO_DEG;
  dev->pitch_deg = atan2f(-ax, sqrtf(ay * ay + az * az)) * RAD_TO_DEG;
  dev->read_count++;
}
