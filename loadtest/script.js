import http from 'k6/http';
import { check, sleep } from 'k6';

export const options = {
  stages: [
    { duration: '3m', target: 20 },
    { duration: '5m', target: 20 },
    { duration: '2m', target: 0 },
  ],
};

const BASE_URL = 'http://cloud-lab1-alb-1434078913.eu-north-1.elb.amazonaws.com';

export default function () {
  const payload = JSON.stringify({
    name: `Device-${__VU}-${__ITER}`,
    description: 'Load test item',
  });
  const params = { headers: { 'Content-Type': 'application/json' } };

  const resPost = http.post(`${BASE_URL}/items`, payload, params);
  check(resPost, {
    'item created status is 200 or 201': (r) => r.status === 200 || r.status === 201,
  });

  let createdId = 1;
  try {
    const body = resPost.json();
    if (body && body.id) {
      createdId = body.id;
    }
  } catch (_) {
  }

  sleep(1);

  for (let i = 0; i < 9; i++) {
    const resList = http.get(`${BASE_URL}/items`);
    check(resList, {
      'get items list status is 200': (r) => r.status === 200,
    });

    const targetId = i === 0 ? createdId : 1;
    const resOne = http.get(`${BASE_URL}/items/${targetId}`);
    check(resOne, {
      'get single item status is 200 or 404': (r) => r.status === 200 || r.status === 404,
    });

    sleep(1);
  }
}