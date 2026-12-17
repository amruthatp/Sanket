// node_id.h - the ONLY thing that differs between the two boards.
//   Board 1 (Wi-Fi access point, has the MPU6050):  #define NODE_ID 1
//   Board 2 (Wi-Fi client):                         #define NODE_ID 2
// Edit, upload to that board, then edit again for the other board. Never upload the same number to both boards.
#pragma once
#define NODE_ID 2
